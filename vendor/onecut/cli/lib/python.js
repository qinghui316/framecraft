import { spawn, spawnSync } from 'node:child_process';
import { cleanupOnInterrupt } from './cdp.js';
import { OmError } from './project.js';

export const pythonCommands = process.platform === 'win32'
  ? [['python', []], ['py', ['-3']]]
  : [['python3', []], ['python', []]];

export function findPython(feature, imports, packages) {
  for (const [command, prefix] of pythonCommands) {
    const result = spawnSync(command, [...prefix, '-c', `import ${imports}`], {
      stdio: 'ignore', timeout: 10_000, windowsHide: true,
    });
    if (result.status === 0) return [command, prefix];
  }
  throw new OmError(`${feature} needs Python 3 with ${packages} (python -m pip install ${packages})`);
}

// Keep Python progress on stderr so commands can emit machine-readable stdout.
export function runPython(feature, imports, packages, script, args) {
  const [command, prefix] = findPython(feature, imports, packages);
  return new Promise((resolve, reject) => {
    const child = spawn(command, [...prefix, '-X', 'utf8', '-u', script, ...args], {
      stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
    });
    const forget = cleanupOnInterrupt(() => child.kill());
    let stdout = '', stderr = '';
    child.stdout.setEncoding('utf8').on('data', (chunk) => { stdout += chunk; });
    child.stderr.setEncoding('utf8').on('data', (chunk) => {
      stderr = (stderr + chunk).slice(-4000);
      process.stderr.write(chunk);
    });
    child.once('error', (error) => reject(new OmError(`${feature}: ${error.message}`)));
    child.once('close', (code, signal) => {
      forget();
      if (code === 0) resolve(stdout.trim());
      else reject(new OmError(`${feature} failed (${signal || `exit ${code}`})${stderr.trim() ? ' — see output above' : ''}`));
    });
  });
}
