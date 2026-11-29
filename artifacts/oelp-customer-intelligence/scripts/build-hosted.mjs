import { build } from 'vite';

process.env.VITE_OELP_HOSTED_MODE = '1';
process.env.PORT ??= '5000';
process.env.BASE_PATH ??= '/';

await build({ configFile: 'vite.config.ts' });
