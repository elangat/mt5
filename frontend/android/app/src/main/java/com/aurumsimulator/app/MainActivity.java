package com.aurumsimulator.app;

import android.os.Bundle;
import android.webkit.WebSettings;
import android.webkit.WebView;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    private long lastPauseAtMs = 0L;

    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        WebView webView = this.bridge != null ? this.bridge.getWebView() : null;
        if (webView != null) {
            WebSettings settings = webView.getSettings();
            // Prefer fresh remote UI after each Render web deploy.
            settings.setCacheMode(WebSettings.LOAD_DEFAULT);
            settings.setDomStorageEnabled(true);
        }
    }

    @Override
    public void onPause() {
        super.onPause();
        lastPauseAtMs = System.currentTimeMillis();
    }

    @Override
    public void onResume() {
        super.onResume();
        // After ~15s in background, soft-reload the hosted UI so web/API deploys
        // show up without uninstalling the APK.
        if (lastPauseAtMs > 0L
                && System.currentTimeMillis() - lastPauseAtMs > 15_000L
                && this.bridge != null
                && this.bridge.getWebView() != null) {
            this.bridge.getWebView().reload();
        }
    }
}
