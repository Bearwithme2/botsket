# Botsket

[![Botsket MCP server](https://glama.ai/mcp/servers/Bearwithme2/botsket/badges/score.svg)](https://glama.ai/mcp/servers/Bearwithme2/botsket)
[![mcptry](https://mcptry.com/badge/com.botsket/search)](https://mcptry.com/servers/com.botsket/search)

Product search for AI shopping agents. Botsket indexes about 400 independent US WooCommerce
stores through their public Store API and tells an agent, for each store, whether it can
actually check out there.

- Website: https://botsket.com
- MCP endpoint (streamable HTTP, no auth): `https://botsket.com/mcp`
- MCP Registry: `com.botsket/search`
- JSON API: `https://botsket.com/api/search?q=...` (OpenAPI at `/openapi.json`)

Botsket sells nothing. Every offer links to the store's own product page.

On [Glama](https://glama.ai/mcp/servers/Bearwithme2/botsket) you can browse the tools, see the
quality score and try the server in the browser with the
[MCP Inspector](https://glama.ai/mcp/inspector) before adding it to a client.

## Tools

| Tool | What it does |
| --- | --- |
| `search_products` | Full-text search across all stores, with price range, stock, sort and an `agent_checkout` filter. At most three offers per store. |
| `get_offer` | Re-checks one offer's price and stock with the store right now. Call it before recommending or buying. |
| `get_store` | What Botsket knows about a store, including its agent-checkout verdict. |

All three are read-only.

### Agent-checkout verdicts

A test agent walked each store from the home page to the card form:

- `clean`: it got there without obstacles.
- `friction`: it met a popup, cookie banner, CAPTCHA or an unconfirmed step.
- `cannot finish`: it could not reach the card form.
- `not tested`: unknown.

## Add it to a client

Any MCP client that supports remote servers:

```json
{
  "mcpServers": {
    "botsket": { "url": "https://botsket.com/mcp" }
  }
}
```

## Run it yourself

Python 3.12+.

```sh
pip install -e .
botsket --db botsket.db crawl data/stores-us.txt   # polite: 3 s between requests per store
botsket --db botsket.db serve --port 8720           # site, JSON API and /mcp
botsket --db botsket.db stdio                       # the MCP tools over stdio instead
```

The Dockerfile runs `botsket stdio` with an empty index in `/data`, which is enough to list
the tools: `docker build -t botsket . && docker run -i --rm botsket`.

The crawler identifies itself as `BotsketBot` and honours robots.txt. Tests are end-to-end
against fixture stores: `pip install -e .[dev] && pytest`.

## License

MIT
