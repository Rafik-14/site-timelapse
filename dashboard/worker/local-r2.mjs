// For tests on this computer: lets the Python programs use the same local bucket as "wrangler dev".
//   node worker/local-r2.mjs <port> <state folder>
import { createServer } from "node:http";
import { fileURLToPath } from "node:url";
import { getPlatformProxy } from "wrangler";

const escape = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);

export async function startLocalR2(port, state) {
  const { env, dispose } = await getPlatformProxy({
    configPath: fileURLToPath(new URL("../wrangler.jsonc", import.meta.url)), persist: { path: `${state}/v3` },
  });
  const server = createServer(async (req, res) => {
    try {
      const url = new URL(req.url, "http://localhost");
      const key = decodeURIComponent(url.pathname).split("/").slice(2).join("/");
      if (req.method === "PUT") {
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        await env.BUCKET.put(key, new Uint8Array(Buffer.concat(chunks)));
        return res.end();
      }
      if (key) {
        const object = await env.BUCKET.get(key);
        if (!object) return res.writeHead(404).end("<Error><Code>NoSuchKey</Code></Error>");
        return res.end(Buffer.from(await object.arrayBuffer()));
      }
      const q = url.searchParams;
      const page = await env.BUCKET.list({
        prefix: q.get("prefix"), startAfter: q.get("start-after") ?? undefined, cursor: q.get("continuation-token") ?? undefined,
      });
      const items = page.objects.map((o) => `<Contents><Key>${escape(o.key)}</Key></Contents>`).join("");
      const more = page.truncated ? `<NextContinuationToken>${escape(page.cursor)}</NextContinuationToken>` : "";
      res.end(`<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">${items}${more}</ListBucketResult>`);
    } catch (e) {
      console.error(e);
      res.writeHead(500).end();
    }
  });
  await new Promise((resolve) => server.listen(port, "127.0.0.1", resolve));
  return { env, close: async () => { server.close(); await dispose(); } };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  await startLocalR2(Number(process.argv[2]), process.argv[3]);
  console.log("Local bucket ready");
}
