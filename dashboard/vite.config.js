import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import fs from 'node:fs';
import path from 'node:path';

// In dev, expose the pipeline's outputs/ directory at /api/payload so the
// dashboard can fetch the live JSON without copying files around.
function payloadPlugin() {
  return {
    name: 'payload-server',
    configureServer(server) {
      server.middlewares.use('/api/payload', (req, res) => {
        const payloadPath = path.resolve(__dirname, '../outputs/dashboard_payload.json');
        try {
          const data = fs.readFileSync(payloadPath, 'utf-8');
          res.setHeader('Content-Type', 'application/json');
          res.end(data);
        } catch (err) {
          res.statusCode = 404;
          res.end(JSON.stringify({ error: 'Run pipeline first: python pipeline/pipeline.py' }));
        }
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), payloadPlugin()],
  server: { port: 5173 },
});
