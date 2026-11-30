# Deployment

The app uses a managed PostgreSQL database on Supabase, the existing FastAPI service on Render, and a static frontend deployed to Vercel or packaged for Android with Capacitor. The Android app still needs an internet connection to reach the API.

## 1. Create the Supabase database

1. Create a Supabase project.
2. In the project dashboard, open **Connect** and copy the PostgreSQL **session pooler** connection URI. Use the URI with SSL enabled (`sslmode=require`); URL-encode special characters in the password.
3. Keep the connection URI private. The app connects directly through the backend, so do not put the database password, Supabase service-role key, or any database credential in the frontend.

The backend accepts `DATABASE_URL` and uses SQLite by default for local development. When a PostgreSQL URL is supplied, SQLAlchemy uses the Psycopg 3 driver. Tables are created at backend startup.

## 2. Run the API on Render

1. Push this repository to GitHub and create a new Render Blueprint from it. Render reads [`render.yaml`](../render.yaml) and uses [`backend/Dockerfile`](../backend/Dockerfile).
2. Set `DATABASE_URL` to the Supabase session-pooler URI in the Render service environment.
3. Render generates `JWT_SECRET` for the service.
4. After the frontend URL is known, set `CORS_ORIGINS` to a comma-separated list containing that exact HTTPS origin, plus `https://localhost` and `capacitor://localhost` for the Android WebView.

The API runs the paper-bot loop in the service process. The current Render blueprint uses the Free plan, which may sleep after inactivity and pause the bot. Upgrade to an always-on plan if continuous background trading is required; review its cost before upgrading.

The Render API URL serves the backend only. Its root shows API status; `/api/health` is the health check and `/docs` lists the API endpoints.

## 3. Deploy the web frontend to Render

The Blueprint also defines a free static site named `mt5-web`. It builds `frontend` and sets `NEXT_PUBLIC_API_URL` to the Render API. After the site is created, add its exact HTTPS origin to the API's `CORS_ORIGINS`, then redeploy the API. The web app streams quotes over WebSocket and polls account data while open, keeping a Free API service active; the bot worker runs in the API process.

## 4. Deploy the web frontend to Vercel (optional)

1. Import the GitHub repository into Vercel and set the project root directory to `frontend`.
2. Set `NEXT_PUBLIC_API_URL` to the HTTPS URL of the Render API, for example `https://mt5-api.onrender.com`.
3. Deploy with the default `npm run build` command. Next.js exports static assets to `frontend/out`.
4. Add the exact Vercel deployment origin to the Render service's `CORS_ORIGINS`, then redeploy the API.

`NEXT_PUBLIC_API_URL` is embedded when the frontend is built, so update it and rebuild when the API URL changes.

## Chart order modes

The chart's Buy and Sell quote buttons place instant paper orders at the current market price. The limit-order tool creates a pending Buy Limit or Sell Limit; Buy Limits must be below Ask, Sell Limits above Bid, and the backend opens a paper position only after the quote reaches the limit. Pending orders are stored in `pending_orders`, created automatically at API startup, so configure Render with the persistent Supabase `DATABASE_URL` before relying on them across restarts.

## Admin panel

The admin panel is available at `/admin/` and is limited by backend authorization to accounts whose `public.users.role` is `admin`. Admin access cannot be granted from the app. To promote an account:

1. Open the dashboard in the browser that should have admin access, then visit `/admin/`. If the current account is not an admin, the page displays its email.
2. In the Supabase SQL editor, promote only the intended account:

   ```sql
   UPDATE public.users SET role = 'admin' WHERE email = 'admin@example.com';
   ```

3. Reload `/admin/`. The dashboard also shows an Admin shortcut for that account.

Balance adjustments are written to the account ledger and admin audit trail. Closed-trade corrections retain before/after values and a reason; the account balance and realized P/L are reconciled with any change to net P/L. The API rejects adjustments or corrections that would make an account balance negative. Admin audit rows are stored in `admin_audit_entries`, created automatically on API startup.

## 5. Build the Android APK

The Capacitor Android project is under `frontend/android`.

1. The Android app defaults to `https://mt5-76i7.onrender.com`. Set `NEXT_PUBLIC_API_URL` in the build environment to override it if the API is deployed at a different URL.
2. From `frontend`, run `npm run android:sync`. This builds the static site and copies it into the Android project.
3. Build a debug APK with `cd android && gradlew.bat assembleDebug` on Windows, or `./gradlew assembleDebug` on macOS/Linux. The build requires JDK 21 and Android SDK platform 36.

The APK bundles the frontend, but still requires an internet connection and the Render API and Supabase database to be available. The API's `CORS_ORIGINS` must include the Android WebView origin (`https://localhost`) and the deployed web frontend origin.

## Local configuration

Use `.env.example` as a reference for local settings. The backend defaults to SQLite and `http://localhost:8000`; export any overrides in your shell or IDE. Hosted credentials belong only in Render's environment settings, not in Git or the Vercel frontend.
