#!/usr/bin/env node
const { spawnSync } = require('node:child_process');
const { join } = require('node:path');

const binary = {
  'linux-x64': 'linux-x64',
  'darwin-arm64': 'macos-arm64',
  'win32-x64': 'windows-x64.exe',
}[`${process.platform}-${process.arch}`];

if (!binary) {
  console.error(`bloodtrees: no binary for ${process.platform}-${process.arch}. See https://github.com/hffmnnj/bloodtrees#install`);
  process.exit(1);
}

const child = spawnSync(join(__dirname, binary), process.argv.slice(2), { stdio: 'inherit' });
if (child.error) {
  console.error(`bloodtrees: ${child.error.message}`);
  process.exit(1);
}
if (child.signal) process.kill(process.pid, child.signal);
process.exitCode = child.status ?? 1;
