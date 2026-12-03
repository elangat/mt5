import type { CapacitorConfig } from "@capacitor/cli";

// Load the hosted web UI so frontend deploys reach Android without reinstalling the APK.
// Backend already uses NEXT_PUBLIC_API_URL / the live API host from that site.
const LIVE_WEB_URL = process.env.CAPACITOR_SERVER_URL || "https://mt5-web-1edu.onrender.com";

const config: CapacitorConfig = {
  appId: "com.aurumsimulator.app",
  appName: "Meta Trader Ghost",
  webDir: "out",
  backgroundColor: "#ffffff",
  server: {
    androidScheme: "https",
    url: LIVE_WEB_URL,
    cleartext: false,
    allowNavigation: [
      "https://mt5-web-1edu.onrender.com/*",
      "https://mt5-76i7.onrender.com/*",
    ],
  },
  android: {
    backgroundColor: "#ffffff",
    allowMixedContent: false,
    webContentsDebuggingEnabled: false,
    zoomEnabled: false,
  },
};

export default config;
