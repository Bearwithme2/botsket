# Botsket

Product search for AI shopping agents. Botsket indexes about 400 independent US WooCommerce
stores through their public Store API and tells an agent, for each store, whether it can
actually check out there.

- Website: https://botsket.com
- MCP endpoint (streamable HTTP, no auth): `https://botsket.com/mcp`
- MCP Registry: `com.botsket/search`
- JSON API: `https://botsket.com/api/search?q=...` (OpenAPI at `/openapi.json`)

Botsket sells nothing. Every offer links to the store's own product page.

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
```

The crawler identifies itself as `BotsketBot` and honours robots.txt. Tests are end-to-end
against fixture stores: `pip install -e .[dev] && pytest`.

## License

MIT
