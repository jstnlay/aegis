/**
 * Unauthenticated CMS liveness probe.
 *
 * Render (and any uptime monitor) needs one endpoint that proves the Strapi
 * process is serving requests. This middleware answers `GET /health` and
 * `GET /health/` before Strapi's query, session and public middlewares run,
 * so the probe touches no database, no plugin and no content type. It
 * returns exactly `{"status":"ok"}` with HTTP 200.
 *
 * Registered first in `config/middlewares.ts`. Keep it there: a health check
 * that waits on a cold database is not a liveness check.
 */
export default () => {
  return async (ctx: any, next: () => Promise<void>) => {
    if (ctx.method === 'GET' && (ctx.path === '/health' || ctx.path === '/health/')) {
      ctx.status = 200;
      ctx.body = { status: 'ok' };
      ctx.set('Cache-Control', 'no-store');
      return;
    }
    await next();
  };
};
