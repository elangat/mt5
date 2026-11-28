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

The paper bot is enabled by default for new accounts and enabled for existing accounts when the backend starts. It operates independently of the browser and evaluates the demonstration price feed. A new entry requires at least 30 price samples, three consecutive momentum windows in the same direction, and alignment between the five-sample fast average, the 20-sample slow average, and the change between the preceding and latest ten-sample averages. The spread must also be within the configured maximum. The bot opens one initial position, then adds at most one position after the scale-in cooldown, only while the existing basket is profitable and the trend remains aligned. Each scale-in increases the lot by 0.01 over the previous bot entry, capped at five times the base lot and five concurrent positions. Total estimated stop-loss exposure is capped by the daily-loss percentage of the account balance. Positions remain open while the confirmed trend continues, with stop-losses active; they close on a stop-loss, confirmed trend reversal, or a randomly selected take-profit from $5.00 to $20.00 credited P/L. The profit target is selected once per position in $0.05 increments and the take-profit is filled at its target price in the simulation. For bot trades only, positive net P/L is multiplied by five and negative net P/L is halved in the simulated balance, ledger, and displayed trade history. This adjustment is an artificial paper-trading rule, not a change to market execution or real-world returns. A 20-second post-close cooldown helps avoid immediate reversals. A daily realized-loss limit pauses new entries. Existing bot positions continue to be managed after the bot is paused.

These filters can reduce impulsive entries but cannot identify guaranteed or reliably profitable trades. The generated feed is random demonstration data, not historical or live XAUUSD data; results do not establish a real-world trading edge.

## Bot configuration

Set these backend environment variables to adjust demo behavior:

- `BOT_VOLUME` (default `0.01` lots)
- `BOT_MAX_OPEN_POSITIONS` (default `5`, clamped to 1-5)
- `BOT_MIN_MOMENTUM` (default `0.05` price units)
- `BOT_MIN_TREND_GAP` (default `0.10` price units)
- `BOT_MIN_TREND_MOVE` (default `0.20` price units)
- `BOT_MAX_SPREAD` (default `0.40` price units)
- `BOT_ADD_COOLDOWN_SECONDS` (default `8`)
- `BOT_STOP_DISTANCE` (default `0.80` price units)
- `BOT_COOLDOWN_SECONDS` (default `20`)
- `BOT_DAILY_LOSS_PERCENT` (default `0.01`, 1% of current account balance)
- `XAUUSD_MARGIN_RATE` (default `0.01`)
