// Create React App's webpack ESLint plugin still loads eslint-config-react-app,
// which expects the eslintrc format and ESLint 8. Lint now runs separately
// through eslint.config.mjs on ESLint 10, so the CRA plugin stays off.
process.env.DISABLE_ESLINT_PLUGIN = 'true';

const script = process.argv[2];
if (script !== 'start' && script !== 'build') {
  console.error('usage: node scripts/run-cra.js <start|build>');
  process.exit(1);
}

require(`react-scripts/scripts/${script}`);
