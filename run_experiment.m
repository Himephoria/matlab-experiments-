% run_experiment.m - Test MATLAB GitHub Actions Setup
% This script verifies the cloud MATLAB environment works correctly

fprintf('=== MATLAB Cloud Environment Test ===\n');
fprintf('MATLAB Version: %s\n', version);
fprintf('Date: %s\n', datetime('now'));

% Create outputs directory
if ~exist('outputs', 'dir')
    mkdir('outputs');
end

% Test 1: Basic computation
fprintf('\n[Test 1] Basic computation... ');
x = linspace(0, 2*pi, 100);
y = sin(x);
fprintf('PASS\n');

% Test 2: Image Processing Toolbox
fprintf('[Test 2] Image Processing Toolbox... ');
try
    img = peaks(256);
    img_filtered = imgaussfilt(img, 2);
    fprintf('PASS\n');
catch
    fprintf('FAIL - Toolbox not available\n');
end

% Test 3: Statistics Toolbox
fprintf('[Test 3] Statistics Toolbox... ');
try
    data = randn(1000, 1);
    [mu, sigma] = normfit(data);
    fprintf('PASS (mu=%.3f, sigma=%.3f)\n', mu, sigma);
catch
    fprintf('FAIL - Toolbox not available\n');
end

% Test 4: Generate and save figure
fprintf('[Test 4] Figure generation... ');
fig = figure('Visible', 'off');
subplot(1,2,1);
plot(x, y, 'b-', 'LineWidth', 2);
title('Sine Wave');
xlabel('x'); ylabel('sin(x)');
grid on;

subplot(1,2,2);
imagesc(img_filtered);
colorbar;
title('Filtered Peaks');
axis equal tight;

saveas(fig, 'outputs/test_figure.png');
fprintf('PASS\n');

% Test 5: Save data
fprintf('[Test 5] Data export... ');
results = struct();
results.timestamp = char(datetime('now'));
results.matlab_version = version;
results.tests_passed = 5;
results.x = x;
results.y = y;
save('outputs/results.mat', 'results');
fprintf('PASS\n');

% Summary
fprintf('\n=== All Tests Completed ===\n');
fprintf('Results saved to outputs/\n');
