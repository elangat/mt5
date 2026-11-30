# Meta Trader Ghost

Meta Trader Ghost is an original XAUUSD paper-trading terminal. It uses a clearly labelled demonstration market feed until a real provider adapter is configured. It never executes broker orders or real payments.

New and existing demo accounts start with the paper bot enabled. Entries require three consecutive momentum confirmations. The bot opens one or two initial positions, then scales in only while the open basket is profitable, increasing each new lot gradually under a stop-risk limit and a five-position cap. Profitable positions can close when momentum fades; stop-loss, take-profit, timeout, and daily loss protections remain active.

Automatic trading is simulated only. The demonstration feed is not a real market feed, and the bot can lose money; profits are not guaranteed.

## Run locally

```powershell
cd backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

cd ../frontend
npm install
npm run dev
```

Open http://localhost:3000. The backend documentation is at http://localhost:8000/docs.

## Docker

```powershell
docker compose up --build
```

## Deployment

The recommended setup is Supabase PostgreSQL for persistence, Render for the FastAPI service, and a static Vercel deployment or Capacitor Android app for the frontend. See [docs/DEPLOYMENT.md](./docs/DEPLOYMENT.md) for setup steps and required environment variables.
