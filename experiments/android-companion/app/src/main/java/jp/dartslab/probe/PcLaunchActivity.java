package jp.dartslab.probe;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * Explicit ADB launch from the owner's PC. Manifest protects this entry point
 * with an Android shell/system permission; the stored, revocable consent and
 * board selection are also required. Never changes Android permissions.
 */
public final class PcLaunchActivity extends Activity {
    static final String ACTION_START = "jp.dartslab.probe.PC_START";
    static final String ACTION_STOP = "jp.dartslab.probe.PC_STOP";
    static final String PREFS = "pc_launch", ADDRESS = "approved_board";
    private static boolean ownedBle, ownedOcr;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private TextView text;
    private boolean waiting;
    private boolean attempted;
    private long requestedAt;
    private PcLaunchGate gate;
    private String address;
    private String ocrNote;
    private final Runnable check = this::checkBoard;

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static void releaseBleOwnership() { ownedBle = false; }
    static void releaseOcrOwnership() { ownedOcr = false; }

    static void stopOwned(Context context) {
        if (ownedOcr) HeaderOcrProbeService.stopInspection();
        if (ownedBle) {
            try {
                context.startService(new Intent(context, ProbeService.class).setAction(ProbeService.STOP));
            } catch (RuntimeException ignored) { /* user can stop from Probe */ }
        }
        ownedBle = ownedOcr = false;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = Math.round(20 * getResources().getDisplayMetrics().density);
        root.setPadding(pad, pad, pad, pad);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            var bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(pad + bars.left, pad + bars.top, pad + bars.right, pad + bars.bottom);
            return insets;
        });
        TextView heading = new TextView(this);
        heading.setText("DartsLab PC連携");
        heading.setTextSize(24);
        root.addView(heading);
        text = new TextView(this);
        text.setTextSize(16);
        text.setPadding(0, pad, 0, pad);
        root.addView(text);
        Button manual = new Button(this);
        manual.setText("Probeの設定・手動受信を開く");
        manual.setOnClickListener(v -> {
            waiting = false;
            ui.removeCallbacks(check);
            startActivity(new Intent(this, MainActivity.class));
            finish();
        });
        root.addView(manual);
        Button cancel = new Button(this);
        cancel.setText("PC連携を停止");
        cancel.setOnClickListener(v -> finishRequest());
        root.addView(cancel);
        setContentView(root);
        handle(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handle(intent);
        if (waiting) ui.post(check);
    }

    @Override protected void onStart() {
        super.onStart();
        ui.removeCallbacks(check);
        if (waiting) ui.post(check);
    }

    @Override protected void onStop() {
        ui.removeCallbacks(check);
        super.onStop();
    }

    @Override protected void onDestroy() {
        ui.removeCallbacks(check);
        super.onDestroy();
    }

    private void finishRequest() {
        waiting = false;
        ui.removeCallbacks(check);
        stopOwned(this);
        finish();
    }

    private void handle(Intent intent) {
        waiting = false;
        ui.removeCallbacks(check);
        String action = intent == null ? null : intent.getAction();
        if (ACTION_STOP.equals(action)) { finishRequest(); return; }
        if (!ACTION_START.equals(action)) { finish(); return; }
        address = prefs(this).getString(ADDRESS, "");
        if (address.isEmpty()) {
            text.setText("初回設定が必要です。Probeを開き、公式アプリに接続した自分のボードを選んで「PC一括起動を許可」を押してください。");
            return;
        }
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            text.setText("付近のデバイスの権限が必要です。Probeの設定から許可してください。");
            return;
        }
        gate = new PcLaunchGate(SystemClock.elapsedRealtime());
        attempted = false;
        waiting = true;
        // Prior explicit opt-in covers this PC-triggered capture. Do not
        // enable the accessibility service or change its settings ourselves.
        ocrNote = "画像転送: ユーザー補助を有効にしてください";
        if (HeaderOcrProbeService.inspecting()) {
            ocrNote = "画像転送: 開始済み";
        } else if (HeaderOcrProbeService.connected() && HeaderOcrProbeService.supported()) {
            int interval = HeaderOcrProbe.normalizePollMs(
                    getSharedPreferences("ocr_transfer", MODE_PRIVATE).getInt("poll_ms", HeaderOcrProbe.DEFAULT_POLL_MS));
            try {
                GameTextProbeService.stopInspection();
                if (HeaderOcrProbeService.startInspection(interval)) {
                    ownedOcr = true;
                    ocrNote = "画像転送: PCの接続待ち";
                }
            } catch (RuntimeException e) {
                ocrNote = "画像転送: 開始失敗。Probeから手動で開始してください";
            }
        }
        show("公式アプリで登録済みボードに接続してください（最長2分待機）");
    }

    private void show(String status) { text.setText(status + "\n\n" + ocrNote); }

    private boolean alreadyConnected() {
        try {
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            if (manager == null) return false;
            for (BluetoothDevice device : manager.getConnectedDevices(BluetoothProfile.GATT)) {
                if (address.equalsIgnoreCase(device.getAddress())) return true;
            }
        } catch (RuntimeException ignored) { }
        return false;
    }

    private void checkBoard() {
        if (!waiting || isFinishing()) return;
        if (!address.equals(prefs(this).getString(ADDRESS, ""))) {
            waiting = false;
            stopOwned(this);
            show("PC一括起動の許可が取り消されました");
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (ProbeService.running) {
            if (!address.equalsIgnoreCase(ProbeService.activeAddress)) {
                waiting = false;
                show("別の機器の通知受信中です。Probeで受信を停止してからやり直してください。");
                return;
            }
            if (ProbeService.receiving) {
                waiting = false;
                show("投球通知: 受信準備完了。PCでプレイしてください。");
                return;
            }
            if (!attempted) { attempted = true; requestedAt = now; }
        }
        if (attempted) {
            if (now - requestedAt >= 25_000 || (!ProbeService.running && now - requestedAt >= 2_000)) {
                waiting = false;
                show("投球受信の準備に失敗しました: " + ProbeService.status);
                return;
            }
            show("投球通知: " + ProbeService.status);
        } else {
            PcLaunchGate.Decision decision = gate.update(now, alreadyConnected());
            if (decision == PcLaunchGate.Decision.TIMEOUT) {
                waiting = false;
                show("登録ボードの接続を確認できませんでした。公式アプリで接続してから再試行してください。");
                return;
            }
            if (decision == PcLaunchGate.Decision.READY) {
                try {
                    startForegroundService(new Intent(this, ProbeService.class)
                            .setAction(ProbeService.START).putExtra(ProbeService.EXTRA_ADDRESS, address));
                    ownedBle = true;
                    attempted = true;
                    requestedAt = now;
                    show("投球通知の受信を開始しています");
                } catch (RuntimeException e) {
                    waiting = false;
                    show("投球受信を開始できません: " + e.getClass().getSimpleName());
                    return;
                }
            }
        }
        ui.postDelayed(check, 500);
    }
}
