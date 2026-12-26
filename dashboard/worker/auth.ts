import { createRemoteJWKSet, jwtVerify, type JWTVerifyGetKey } from "jose";

export type Env = {
  BUCKET: R2Bucket;
  DB: D1Database;
  TEAM_DOMAIN?: string; // https://<team>.cloudflareaccess.com
  POLICY_AUD?: string; // the Access application's audience tag
  ADMINS?: string; // emails, separated by commas
  DEV_EMAIL?: string; // local tests only
};
export type User = { email: string; role: "admin" | "viewer" };

const LOCAL = ["localhost", "127.0.0.1"];
const keys = new Map<string, JWTVerifyGetKey>();

/**
 * Who is signed in, or null. Cloudflare Access decides who may sign in and signs a token; this
 * checks the token itself, so nothing is served if Access was never turned on.
 */
export async function identify(request: Request, env: Env): Promise<User | null> {
  let email: unknown;
  if (env.DEV_EMAIL && LOCAL.includes(new URL(request.url).hostname)) {
    email = env.DEV_EMAIL;
  } else {
    const token = request.headers.get("Cf-Access-Jwt-Assertion");
    if (!token || !env.TEAM_DOMAIN || !env.POLICY_AUD) return null;
    const issuer = env.TEAM_DOMAIN.trim().replace(/\/+$/, "");
    if (!keys.has(issuer)) keys.set(issuer, createRemoteJWKSet(new URL(`${issuer}/cdn-cgi/access/certs`)));
    try {
      const { payload } = await jwtVerify(token, keys.get(issuer)!, {
        issuer, audience: env.POLICY_AUD.trim(), algorithms: ["RS256"],
      });
      email = payload.email;
    } catch (e) {
      console.warn("Token refused:", (e as Error).message);
      return null;
    }
  }
  if (typeof email !== "string" || !email) return null; // for example a service token
  const admins = (env.ADMINS ?? "").toLowerCase().split(",").map((a) => a.trim());
  return { email, role: admins.includes(email.trim().toLowerCase()) ? "admin" : "viewer" };
}
