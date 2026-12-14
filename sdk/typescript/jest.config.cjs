/** @type {import('jest').Config} */
module.exports = {
  testEnvironment: "node",
  // CLI integration tests need startup headroom on shared runners.
  testTimeout: 30_000,
  setupFilesAfterEnv: ["<rootDir>/tests/setupCodexHome.ts"],
  moduleNameMapper: {
    "^(\\.{1,2}/.*)\\.js$": "$1",
  },
  testMatch: ["**/tests/**/*.test.ts"],
  transform: {
    "^.+\\.tsx?$": ["@swc/jest", { jsc: { parser: { syntax: "typescript" } } }],
  },
};
