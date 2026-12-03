import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.aurumsimulator.app",
  appName: "Meta Trader Ghost",
  webDir: "out",
  backgroundColor: "#ffffff",
  server: {
    androidScheme: "https",
  },
  android: {
    backgroundColor: "#ffffff",
    allowMixedContent: false,
    webContentsDebuggingEnabled: false,
    zoomEnabled: false,
  },
};

export default config;
