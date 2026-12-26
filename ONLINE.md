# Putting the dashboard online

You and your client open the same address on any phone or computer. Each person signs in with a code sent
to their email. No domain name is needed.

| | Administrator | Viewer |
|---|---|---|
| Watch photos, compare, play and download videos | Yes | Yes |
| See intrusion alerts | Yes | Yes |
| Hide photos, make and delete videos, change alert settings | Yes | No |

Videos are built by FFmpeg on the office computer. A request waits until `run.py --office` is running there.

## 1. Before you start

- Do section 1 of [SETUP-4G.md](SETUP-4G.md): a Cloudflare account, R2, and the `site-timelapse` bucket.
- Install Node.js 22 or newer.

## 2. Send the dashboard to Cloudflare

```powershell
cd dashboard
npm install
npx wrangler login
npm run deploy
```

`wrangler login` opens your browser to connect your account. `npm run deploy` creates the database and prints
your address, such as `https://site-timelapse.yourname.workers.dev`. It shows no photos yet: everything is
refused until the login below is set up.

## 3. Turn on the login

Cloudflare sometimes renames its menus. If a name differs, look for the closest one.

1. In the Cloudflare dashboard, set up **Zero Trust** with the Free plan. You choose a team name, which gives
   your team address: `https://TEAM.cloudflareaccess.com`.
2. Open **Workers & Pages > site-timelapse > Access**, choose **Protect this Worker behind Access**, then
   **All traffic**.
3. In **Zero Trust > Access > Applications**, open the new application and edit its policy: action **Allow**,
   include **Emails**, and list exactly your email and your client's. Remove any wider rule, such as an email
   domain: `gmail.com` would let in everyone with a Gmail address.
4. In the Zero Trust authentication settings, check that **One-time PIN** is a login method.
5. Copy the application's **Audience (AUD) tag**.

## 4. Tell the dashboard who is who

Run each line in the `dashboard` folder. It asks for the value:

```powershell
npx wrangler secret put TEAM_DOMAIN
npx wrangler secret put POLICY_AUD
npx wrangler secret put ADMINS
```

| Name | Value |
|---|---|
| `TEAM_DOMAIN` | `https://TEAM.cloudflareaccess.com` |
| `POLICY_AUD` | The Audience tag |
| `ADMINS` | Your email. For several administrators, separate them with commas. |

Everyone else allowed in step 3 is a viewer.

## 5. Check it

1. Open the address in a private window. It must ask you to sign in **before** showing anything.
2. Sign in with your email: your name is at the top, and you see **Export video**.
3. Sign in with a second email from the list: it says "view only", and there is no export or hide button.
4. Try an email that is not on the list: no code arrives, or access is refused.

Send the address to your client only after these four checks.

## Later

- **Add or remove a person:** edit the email list in step 3.
- **Update the dashboard:** `npm run deploy` again.
- **Free limits:** 100,000 requests a day. Each photo shown for the first time is one request, so that is about
  160 complete plays a day; photos already seen come from the browser. R2 storage is free up to 10 GB.

## Working on it without Cloudflare

```powershell
npm test
```

This runs the online part on your computer with test logins. Nothing is sent to Cloudflare.
