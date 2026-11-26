# Paper-trading engine

## Execution model

- BUY entry: ask price plus configured slippage.
- SELL entry: bid price minus configured slippage.
- BUY exit: bid price minus configured slippage.
- SELL exit: ask price plus configured slippage.

For USD accounts:

- BUY gross P/L = `(exit - entry) x contract size x lots`
- SELL gross P/L = `(entry - exit) x contract size x lots`
- Net P/L = gross P/L - commission

The contract size and costs are environment-configurable. Every result is simulated and not withdrawable.

## Automatic demo bot

The paper bot is enabled by default for new accounts and enabled for existing accounts when the backend starts. It operates independently of the browser and evaluates the demonstration price feed. Entries require three consecutive momentum windows to agree; on a strong confirmed signal it opens two small positions, otherwise one. It adds at most one position after the scale-in cooldown and only while the existing basket is profitable. Each scale-in increases the lot by 0.01 over the previous bot entry, capped at five times the base lot and five concurrent positions. Total estimated stop-loss exposure is capped by the daily-loss percentage of the account balance. Profitable positions close when momentum fades, in addition to the configured take-profit; stop-losses remain active and positions time out after 30 seconds. A 20-second post-close cooldown helps avoid immediate reversals. A daily realized-loss limit pauses new entries. Existing bot positions continue to be managed after the bot is paused.

These filters can reduce impulsive entries but cannot identify guaranteed or reliably profitable trades. The generated feed is random demonstration data, not historical or live XAUUSD data; results do not establish a real-world trading edge.

## Bot configuration

Set these backend environment variables to adjust demo behavior:

- `BOT_VOLUME` (default `0.01` lots)
- `BOT_MAX_OPEN_POSITIONS` (default `5`, clamped to 1-5)
- `BOT_MIN_MOMENTUM` (default `0.05` price units)
- `BOT_ADD_COOLDOWN_SECONDS` (default `8`)
- `BOT_STOP_DISTANCE` (default `0.80` price units)
- `BOT_TARGET_DISTANCE` (default `1.20` price units)
- `BOT_COOLDOWN_SECONDS` (default `20`)
- `BOT_MAX_DURATION_SECONDS` (default `30`)
- `BOT_DAILY_LOSS_PERCENT` (default `0.01`, 1% of current account balance)
- `XAUUSD_MARGIN_RATE` (default `0.01`)
