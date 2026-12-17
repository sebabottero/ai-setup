// Bug-finding lint for a TypeScript repo (typescript-eslint, type-aware). Copy to the repo root as eslint.config.js.
// Install first (ask the user: it changes the lockfile): eslint, typescript-eslint; plus @typescript/typescript6
// only if you keep the shim below (without it installed, the shim throws: delete the block on TS 6 or lower).
// This file is ESM: it needs "type": "module" in package.json, or save it as eslint.config.mjs.
// In package.json put the run command in the verify script, warnings count as failures:
//   "lint": "eslint --max-warnings 0 ."      (then "verify": "... && npm run lint")
// Type-aware rules only see files that belong to a tsconfig: a file in none is an error, never a silent skip.
// Add every linted folder to a tsconfig `include`, or to a tsconfig.eslint.json that extends the main one.
const FILES = ['src/**/*.{ts,tsx}', 'tests/**/*.{ts,tsx}']; // adjust to the repo's real source and test folders

// --- optional shim: only for TypeScript 7+, which typescript-eslint cannot load yet -------------------------
// shortcut: points typescript-eslint at a TS 6 copy (npm i -D @typescript/typescript6); remove once
// typescript-eslint supports the TS in use. Also add to the target AGENTS.md:
//   - Remove the TS 6 shim in eslint.config.js once typescript-eslint supports TS 7 (until YYYY-MM-DD)
// Delete this block when the repo is on TypeScript 6 or lower.
import Module, { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const ts6 = require.resolve('@typescript/typescript6');
const ts6Dir = ts6.replace(/[\\/]lib[\\/]typescript\.js$/, '');
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, parent, ...rest) {
  const fromLinter = /node_modules[\\/](@typescript-eslint|typescript-eslint|ts-api-utils)[\\/]/.test(parent?.filename ?? '');
  if (fromLinter && request === 'typescript') return ts6;
  // type-aware rules (projectService) also load typescript/lib/tsserverlibrary
  if (fromLinter && request.startsWith('typescript/')) {
    return resolve.call(this, ts6Dir + request.slice('typescript'.length), parent, ...rest);
  }
  return resolve.call(this, request, parent, ...rest);
};
// --- end optional shim ---------------------------------------------------------------------------------------

// dynamic import on purpose: static imports run before the shim above and would load the wrong TypeScript
const { default: tseslint } = await import('typescript-eslint');

export default [
  { ignores: ['dist/', 'node_modules/', 'coverage/'] },
  ...tseslint.configs.recommendedTypeChecked.map((c) => ({ ...c, files: FILES })),
  {
    files: FILES,
    languageOptions: { parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname } },
    // an `eslint-disable` that no longer silences anything is itself an error
    linterOptions: { reportUnusedDisableDirectives: 'error' },
  },
];
