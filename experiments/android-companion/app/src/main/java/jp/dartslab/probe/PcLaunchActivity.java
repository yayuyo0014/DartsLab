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
    static final String ACTION_PREPARE = PcLaunchGate.PREPARE;
    static final String ACTION_RECEIVE = PcLaunchGate.RECEIVE;
    static final String ACTION_STOP = PcLaunchGate.STOP;
    static final String PREFS = "pc_launch", ADDRESS = "approved_board";
    private static boolean ownedBle, ownedOcr;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private TextView text;
    private Button receive;
    private boolean waiting, resumed;
    private long manualRequestAt = -1;
    private long requestedAt;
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
        receive = new Button(this);
        receive.setText("投球通知を受信開始");
        receive.setOnClickListener(v -> requestReceive());
        root.addView(receive);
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
        // A recreated activity must not replay a previous receive click.
        if (state != null && getIntent() != null && ACTION_RECEIVE.equals(getIntent().getAction())) {
            handle(new Intent().setAction(ACTION_PREPARE));
        } else {
            handle(getIntent());
        }
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handle(intent);
    }

    @Override protected void onStart() {
        super.onStart();
        ui.removeCallbacks(check);
        if (waiting) ui.post(check);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        dispatchReceive();
    }

    @Override protected void onPause() {
        resumed = false;
        super.onPause();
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
        manualRequestAt = -1;
        waiting = false;
        ui.removeCallbacks(check);
        stopOwned(this);
        finish();
    }

    private void handle(Intent intent) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_STOP.equals(action)) { finishRequest(); return; }
        boolean prepare = ACTION_PREPARE.equals(action) || PcLaunchGate.LEGACY_START.equals(action);
        if (!prepare && !ACTION_RECEIVE.equals(action)) { finish(); return; }
        address = prefs(this).getString(ADDRESS, "");
        ocrNote = HeaderOcrProbeService.inspecting() ? "画像転送: 開始済み" : "画像転送: 未開始";
        if (address.isEmpty()) {
            waiting = false;
            receive.setEnabled(false);
            text.setText("初回設定が必要です。Probeを開き、公式アプリに接続した自分のボードを選んで「PC一括起動を許可」を押してください。");
            return;
        }
        if (prepare) {
            manualRequestAt = -1;
            // Only OCR can start here. In particular, no BLE lookup, service
            // start, delayed polling, or pending receive request is created.
            waiting = false;
            ui.removeCallbacks(check);
            receive.setEnabled(true);
            if (!HeaderOcrProbeService.inspecting()) {
                ocrNote = "画像転送: ユーザー補助を有効にしてください";
                if (HeaderOcrProbeService.connected() && HeaderOcrProbeService.supported()) {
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
            }
            show("公式アプリでボードに接続してから、投球通知を受信開始してください。自動でBluetooth接続は行いません。");
            return;
        }
        // Consume the explicit ADB button action only when the activity is
        // foreground, not after a later unlock/reconnect.
        manualRequestAt = SystemClock.elapsedRealtime();
        if (resumed) ui.post(this::dispatchReceive);
    }

    private void dispatchReceive() {
        if (!resumed || manualRequestAt < 0 || isFinishing()) return;
        long age = SystemClock.elapsedRealtime() - manualRequestAt;
        manualRequestAt = -1;
        if (age < 0 || age >= 3_000) {
            show("受信開始要求の有効期限が切れました。もう一度受信開始を押してください。");
            return;
        }
        requestReceive();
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

    /** Exactly one explicit action, with no retry if the board is not connected. */
    private void requestReceive() {
        if (waiting) {
            show("投球通知の開始処理中です。");
            return;
        }
        address = prefs(this).getString(ADDRESS, "");
        boolean approved = !address.isEmpty();
        boolean permission = checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                == PackageManager.PERMISSION_GRANTED;
        boolean linked = approved && permission && alreadyConnected();
        PcLaunchGate.Decision decision = PcLaunchGate.decide(ACTION_RECEIVE, approved, permission, linked);
        switch (decision) {
            case NEED_APPROVAL:
                show("先にProbeの設定で自分のボードを登録・許可してください。");
                return;
            case NEED_PERMISSION:
                show("付近のデバイスの権限が必要です。Probeの設定を確認してください。");
                return;
            case NOT_CONNECTED:
                show("登録済みボードが未接続です。公式アプリで接続してから、もう一度受信開始を押してください。");
                return;
            case READY:
                break;
            default:
                return;
        }
        if (ProbeService.running) {
            if (!address.equalsIgnoreCase(ProbeService.activeAddress)) {
                show("別の機器の通知受信中です。Probeで停止してからやり直してください。");
                return;
            }
            if (ProbeService.receiving) {
                show("投球通知: 受信準備完了。");
                return;
            }
        } else {
            try {
                startForegroundService(new Intent(this, ProbeService.class)
                        .setAction(ProbeService.START).putExtra(ProbeService.EXTRA_ADDRESS, address));
                ownedBle = true;
            } catch (RuntimeException e) {
                show("投球受信を開始できません: " + e.getClass().getSimpleName());
                return;
            }
        }
        waiting = true;
        requestedAt = SystemClock.elapsedRealtime();
        receive.setEnabled(false);
        show("投球通知の受信を開始しています");
        ui.removeCallbacks(check);
        ui.postDelayed(check, 500);
    }

    /** Observe only an already requested service; never starts or retries BLE. */
    private void checkBoard() {
        if (!waiting || isFinishing()) return;
        if (!address.equals(prefs(this).getString(ADDRESS, ""))) {
            waiting = false;
            stopOwned(this);
            receive.setEnabled(false);
            show("PC一括起動の許可が取り消されました");
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (ProbeService.running && address.equalsIgnoreCase(ProbeService.activeAddress)
                && ProbeService.receiving) {
            waiting = false;
            receive.setEnabled(true);
            show("投球通知: 受信準備完了。PCでプレイしてください。");
            return;
        }
        if (now - requestedAt >= 25_000 || (!ProbeService.running && now - requestedAt >= 2_000)) {
            waiting = false;
            receive.setEnabled(true);
            show("投球受信の準備に失敗しました: " + ProbeService.status + "。公式アプリの接続を確認して再試行してください。");
            return;
        }
        show("投球通知: " + ProbeService.status);
        ui.postDelayed(check, 500);
    }
}
