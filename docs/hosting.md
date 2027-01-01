# Host the files

A price list is three static files. Any host that serves files over HTTPS works: there is no
server to run. This page covers the paths, the two headers worth setting, and common hosts.

## The three paths

`pricebook build` writes them into `site/`. Upload that folder's contents so that these
addresses answer, at the exact origin your price list names in `seller`:

| Address | File |
|---|---|
| `https://shop.example/.well-known/pricebook.json` | the signed price list |
| `https://shop.example/.well-known/pricebook-keys.json` | your public key set |
| `https://shop.example/PRICEBOOK.md` | the readable summary and its pin |

A second price list at the same origin, for example one in another currency, is a **book**:
set `book = "usdc"` in its `pricebook.toml` and `build` writes it to
`/.well-known/pricebook/usdc.json`, beside the others. Buyers ask for it with
`pricebook quote --book usdc`. All books share the one key set, and `PRICEBOOK.md` pins the
default book only.

Four things go wrong most often:

- **The folder is hidden.** `.well-known` starts with a dot, and some upload tools and site
  builders skip such folders. Check the addresses after every deploy.
- **The origin differs.** `https://www.shop.example` and `https://shop.example` are different
  origins. A price list that names one and is served from the other is refused with
  `origin_mismatch`.
- **A redirect.** Buyers do not follow redirects for these files, so they must answer `200`
  directly, with no redirect to add a slash, `www` or a language prefix.
- **The bytes change.** The signed file must reach the buyer byte for byte. Compression in
  transit is fine; a host that minifies, re-indents or rewrites JSON breaks it
  (`non_canonical`).

## Two headers

Programs on servers read the files whatever the headers say. Agents and checkers that run in a
web browser, such as the [playground](https://www.pricebook.md/playground/), can read
them only if the response allows it. The files are public, so allow it:

| Header | Value | Why |
|---|---|---|
| `Access-Control-Allow-Origin` | `*` | Lets code on other sites read the files |
| `Content-Type` | `application/json` for the two JSON files, `text/markdown; charset=utf-8` for `PRICEBOOK.md` | So browsers and tools show them correctly |

## Vercel

Put the contents of `site/` in your project's output folder and add this to `vercel.json`:

```json
{
  "headers": [
    {
      "source": "/.well-known/(.*)",
      "headers": [
        { "key": "Access-Control-Allow-Origin", "value": "*" },
        { "key": "Content-Type", "value": "application/json" }
      ]
    },
    {
      "source": "/PRICEBOOK.md",
      "headers": [
        { "key": "Access-Control-Allow-Origin", "value": "*" },
        { "key": "Content-Type", "value": "text/markdown; charset=utf-8" }
      ]
    }
  ]
}
```

The sample seller of these docs, `https://www.pricebook.md`, is served this way.

## Netlify and Cloudflare Pages

Both read a file named `_headers` at the root of the published folder:

```text
/.well-known/pricebook.json
  Access-Control-Allow-Origin: *
  Content-Type: application/json
/.well-known/pricebook-keys.json
  Access-Control-Allow-Origin: *
  Content-Type: application/json
/PRICEBOOK.md
  Access-Control-Allow-Origin: *
  Content-Type: text/markdown; charset=utf-8
```

## GitHub Pages

GitHub Pages already sends `Access-Control-Allow-Origin: *`, and it cannot be given custom
headers. If the site is built with Jekyll, which is the default when you publish from a branch,
add an empty file named `.nojekyll` at the root. Otherwise Jekyll leaves out `.well-known`.

## Check the live files

From anywhere, after each deploy:

```console
curl -sI https://shop.example/.well-known/pricebook.json
pricebook quote https://shop.example api.call=1 --explain
```

The first line of the quote says what was checked:

```text
verified https://shop.example: serial 1 (first), matches its PRICEBOOK.md
```

Or paste your address into the playground's **Quote a seller** tab, which also tells you whether
a browser can read the files.

## Next

- [Accept receipts in your backend](accept.md)
- [Change prices safely](change-prices.md)
- [Rotate your signing key](rotate-keys.md)
