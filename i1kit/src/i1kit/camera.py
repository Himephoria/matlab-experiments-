"""The camera term of

    signal[light, patch, channel] = gain[light, channel] * sum_wl( stimulus[light, patch, wl] * q[channel, wl] )

where stimulus = light (already times any filter) x patch reflectance, all measured.
q is solved from the signals. It is only meant to make this sum come out right for
these lights and this kind of patch; parts of q the stimuli cannot see are left to a
smoothness penalty and do not affect the predictions.

gain is 1 when the signals are raw linear values at a common exposure. With
`free_gain` each (light, channel) gets its own factor, which is what flat-fielded
signals need (dividing by a white frame scales every light and channel separately)."""

from __future__ import annotations

import numpy as np

LAMBDAS = np.logspace(-8, 0, 9)


def _solve_q(a: np.ndarray, s: np.ndarray, lam: float) -> np.ndarray:
    n = a.shape[1]
    d2 = np.diff(np.eye(n), 2, axis=0)
    ata = a.T @ a
    return np.linalg.solve(ata + lam * np.trace(ata) / n * (d2.T @ d2) + 1e-15 * np.eye(n), a.T @ s)


def fit(stim: np.ndarray, sig: np.ndarray, lam: float, free_gain: bool = False,
        iters: int = 200) -> tuple[np.ndarray, np.ndarray]:
    """stim: [lights, patches, wl]; sig: [lights, patches, channels].
    Returns q[channels, wl] and gain[lights, channels]."""
    n_l, _, n_wl = stim.shape
    n_c = sig.shape[2]
    q, gain = np.zeros((n_c, n_wl)), np.ones((n_l, n_c))
    for c in range(n_c):
        g = np.ones(n_l)
        for _ in range(iters if free_gain else 1):
            a = (stim * g[:, None, None]).reshape(-1, n_wl)
            qc = _solve_q(a, sig[:, :, c].reshape(-1), lam)
            if not free_gain:
                break
            p = stim @ qc  # [lights, patches], prediction at gain 1
            new = np.einsum("lp,lp->l", sig[:, :, c], p) / np.maximum(np.einsum("lp,lp->l", p, p), 1e-300)
            new /= new[0]  # one light fixes the scale; q carries it
            done = np.max(np.abs(new - g)) < 1e-10
            g = new
            if done:
                break
        q[c], gain[:, c] = qc, g
    return q, gain


def predict(stim: np.ndarray, q: np.ndarray, gain: np.ndarray | None = None) -> np.ndarray:
    """[lights, patches, channels]"""
    out = stim @ q.T
    return out if gain is None else out * gain[:, None, :]


def rel_rms(pred: np.ndarray, meas: np.ndarray) -> np.ndarray:
    """Per channel: RMS error relative to the RMS signal."""
    axes = tuple(range(pred.ndim - 1))
    return np.sqrt(np.mean((pred - meas) ** 2, axis=axes) / np.mean(meas**2, axis=axes))


def choose_lambda(stim: np.ndarray, sig: np.ndarray, free_gain: bool, folds: int = 4) -> float:
    """Cross-validate over patches (never over wavelengths or lights)."""
    n_p = stim.shape[1]
    idx = np.arange(n_p)
    errs = []
    for lam in LAMBDAS:
        e = []
        for f in range(folds):
            test = idx % folds == f
            if test.all() or not test.any():
                continue
            q, g = fit(stim[:, ~test], sig[:, ~test], lam, free_gain)
            e.append(rel_rms(predict(stim[:, test], q, g), sig[:, test]).mean())
        errs.append(np.mean(e))
    return float(LAMBDAS[int(np.argmin(errs))])


def fit_with_holdout(stim: np.ndarray, sig: np.ndarray, free_gain: bool = False,
                     holdout_every: int = 4) -> dict:
    """Hold out every n-th patch, pick the smoothness weight on the rest, and report
    how well the held-out patches are predicted. The returned q is refit on all patches."""
    n_p = stim.shape[1]
    test = np.arange(n_p) % holdout_every == holdout_every - 1
    if n_p < 8 or test.sum() < 2:
        raise ValueError(f"{n_p} patches is too few to hold some out")
    lam = choose_lambda(stim[:, ~test], sig[:, ~test], free_gain)
    q_tr, g_tr = fit(stim[:, ~test], sig[:, ~test], lam, free_gain)
    q, gain = fit(stim, sig, lam, free_gain)
    return {
        "q": q, "gain": gain, "lambda": lam, "holdout_patches": np.flatnonzero(test).tolist(),
        "holdout_rel_rms": rel_rms(predict(stim[:, test], q_tr, g_tr), sig[:, test]).tolist(),
        "train_rel_rms": rel_rms(predict(stim[:, ~test], q_tr, g_tr), sig[:, ~test]).tolist(),
    }
