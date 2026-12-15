# StratScorer vanaf je werkplek

Vervang `SERVER_IP` in alle voorbeelden door het LAN-adres van de server. Gebruik **http://SERVER_IP:5000/mcp** met Streamable HTTP. MCP_WEB=1 gebruikt dezelfde poort als de website. Iedereen met netwerktoegang kan resultaten en systeeminformatie lezen zonder token. HTTP is onversleuteld. Houd de server achter je firewall. Een cloudmodel kan gegevens ontvangen via je client.

## Verbinding testen

Voer hier `python check_mcp.py --url http://SERVER_IP:5000/mcp` uit met Python 3. Gebruik eventueel `--result-id 123` met een bekende ID. Verwacht 20 leestools. Vergelijk de aantallen met Browse en Strategy League. Uitsluitend voor een geïsoleerde ontwikkelserver gebruik je `python check_mcp.py --url http://SERVER_IP:5001/mcp`.

## Client instellen

Verwijder de eerdere StratScorer-instellingen inclusief headers en tokenverwijzingen. Start je client opnieuw na de wijziging.

- **Codex CLI** — neem `codex.toml` over in `~/.codex/config.toml` of op Windows `$HOME\.codex\config.toml`. Vervang de eerdere stratscorer-secties inclusief de oude .env-subsectie. Bewaar andere servers. Voer `codex mcp list` uit en start `codex`. Controleer in de sessie met `/mcp`.
- **Claude Code** — voeg de inhoud van `claude-code.json` samen met `.mcp.json` in de vertrouwde projectmap. Gebruik `claude mcp list` en bevestig het project indien gevraagd. Dit voorbeeld is voor de lokaal draaiende Claude Code-client. De webconnector van Claude kan dit privé-adres niet rechtstreeks bereiken.
- **Hermes** — voeg `hermes.yaml` toe aan `~/.hermes/config.yaml`. Combineer bestaande mcp_servers-items.
- **OpenClaw** — voeg `openclaw.json` samen met `~/.openclaw/openclaw.json`. Test met `openclaw mcp doctor stratscorer --probe` en start een nieuwe sessie.

Vraag vervolgens aan je agent om via StratScorer `get_queue_status` en `search_results` met limit 5 uit te voeren. De leestools kunnen geen backtests starten, gegevens wijzigen of strategiebroncode ophalen.

## Strategieën en tijdframes

- Vraag om de top vijf uit Strategy League via `get_rankings(limit=5)`. Elke strategie verschijnt eenmaal met haar beste tijdframe. Bij minder dan vijf strategieën is de lijst korter.
- Vraag om alle backtests via `search_results(limit=50)` en laat de agent alle pagina’s doorlopen. Ook herhaalde tests en lage scores tellen mee.
- Gebruik `get_result` met de resultaat-ID voor één backtest. Met `get_rankings(view="median")` krijg je de afzonderlijke ranglijst per bronversie en tijdframe.
