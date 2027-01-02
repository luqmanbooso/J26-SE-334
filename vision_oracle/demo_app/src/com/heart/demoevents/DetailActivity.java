package com.heart.demoevents;

import android.app.Activity;
import android.net.ConnectivityManager;
import android.net.ProxyInfo;
import android.os.Bundle;
import android.widget.TextView;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.URL;
import java.util.Scanner;
import org.json.JSONObject;

/** Loads one event from the server. PLANTED BUG: a failed request is shown as the text "null". */
public class DetailActivity extends Activity {
    private static final String SERVER = "http://127.0.0.1:8090/events/";

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.detail);
        ((TextView) findViewById(R.id.event_title)).setText(getIntent().getStringExtra("title"));
        findViewById(R.id.back_to_events).setOnClickListener(v -> finish());
        String event = getIntent().getStringExtra("event");
        new Thread(() -> {
            JSONObject data = load(event);
            runOnUiThread(() -> {
                show(R.id.event_date, data, "date");
                show(R.id.event_venue, data, "venue");
                show(R.id.event_price, data, "price");
            });
        }).start();
    }

    private void show(int viewId, JSONObject data, String field) {
        String value = data == null ? null : data.optString(field);
        ((TextView) findViewById(viewId)).setText(String.valueOf(value));  // the bug: null becomes "null"
    }

    private JSONObject load(String event) {
        try {
            HttpURLConnection connection = (HttpURLConnection) new URL(SERVER + event).openConnection(systemProxy());
            connection.setConnectTimeout(4000);
            connection.setReadTimeout(4000);
            if (connection.getResponseCode() != 200) return null;
            try (Scanner body = new Scanner(connection.getInputStream(), "UTF-8").useDelimiter("\\A")) {
                return new JSONObject(body.next());
            }
        } catch (Exception failed) {
            return null;
        }
    }

    /** Android skips the system proxy for 127.0.0.1, so it is read here. */
    private Proxy systemProxy() {
        ProxyInfo info = getSystemService(ConnectivityManager.class).getDefaultProxy();
        if (info == null || info.getHost() == null || info.getHost().isEmpty() || info.getPort() <= 0) return Proxy.NO_PROXY;
        return new Proxy(Proxy.Type.HTTP, InetSocketAddress.createUnresolved(info.getHost(), info.getPort()));
    }
}
