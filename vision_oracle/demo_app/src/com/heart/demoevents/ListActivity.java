package com.heart.demoevents;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Button;

public class ListActivity extends Activity {
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.list);
        open(R.id.event_jazz, "jazz");
        open(R.id.event_food, "food");
        open(R.id.event_books, "books");
        open(R.id.event_run, "run");
    }

    private void open(int buttonId, String event) {
        Button button = findViewById(buttonId);
        button.setOnClickListener(v -> startActivity(new Intent(this, DetailActivity.class)
                .putExtra("event", event).putExtra("title", button.getText().toString())));
    }
}
