module.exports = {
  root: true,
  env: { browser: true, es2020: true },
  extends: [
    'eslint:recommended',
    'plugin:@typescript-eslint/recommended',
    'plugin:react-hooks/recommended',
  ],
  ignorePatterns: ['dist', '.eslintrc.cjs', 'src/sdk/world/schema.d.ts'],
  parser: '@typescript-eslint/parser',
  plugins: ['react-refresh'],
  rules: {
    'react-refresh/only-export-components': 'off',
    '@typescript-eslint/no-unused-vars': [
      'error',
      {
        argsIgnorePattern: '^_',
        varsIgnorePattern: '^_',
        caughtErrorsIgnorePattern: '^_',
      },
    ],
    // Only src/sdk/world may name a World API path (world-contract spec).
    'no-restricted-syntax': [
      'error',
      {
        selector: 'Literal[value=/\\/api\\/world/]',
        message:
          'Do not name a /api/world path here. Call the World API through src/sdk/world.',
      },
      {
        selector: 'TemplateElement[value.raw=/\\/api\\/world/]',
        message:
          'Do not name a /api/world path here. Call the World API through src/sdk/world.',
      },
    ],
  },
  overrides: [
    {
      // The SDK is the one place a World path may appear.
      files: ['src/sdk/world/**'],
      rules: { 'no-restricted-syntax': 'off' },
    },
    {
      // The SDK imports nothing from the rest of the app; it must be movable
      // to its own package.
      files: ['src/sdk/world/**'],
      rules: {
        'no-restricted-imports': [
          'error',
          {
            patterns: [
              {
                group: ['@/*', 'src/*', '../*'],
                message:
                  'src/sdk/world must not import from the rest of the app (only its own files and packages).',
              },
            ],
          },
        ],
      },
    },
    {
      // Tests may use the shared MSW server and nothing else from the app.
      files: ['src/sdk/world/**/*.test.ts'],
      rules: {
        'no-restricted-imports': [
          'error',
          {
            patterns: [
              {
                group: ['@/*', '!@/test', 'src/*', '../*'],
                message:
                  'src/sdk/world must not import from the rest of the app (tests may import @/test/ only).',
              },
            ],
          },
        ],
      },
    },
  ],
}
