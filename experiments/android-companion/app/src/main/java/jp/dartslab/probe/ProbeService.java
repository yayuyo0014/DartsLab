package jp.dartslab.probe;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.SystemClock;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.UUID;

/**
 * Registers an independent GATT client on the phone's existing physical link.
 * Never writes a characteristic/descriptor, does not scan, and does not call
 * disconnect() or remove a bond. Closing releases only this client.
 */
public final class ProbeService extends Service {
    static final String START = "jp.dartslab.probe.START";
    static final String STOP = "jp.dartslab.probe.STOP";
    static final String EXTRA_ADDRESS = "address";
    static final UUID NOTIFY = UUID.fromString("6e40fff6-b5a3-f393-e0a9-e50e24dcca9e");

    static volatile boolean running = false, receiving = false;
    static volatile String activeAddress = "";
    static volatile String status = "公式アプリで接続してから機器一覧を更新してください";
    static volatile int hits = 0, changes = 0;
    static volatile String liveStatus = "PC転送未開始";
    private static final ArrayDeque<String> recent = new ArrayDeque<>();
    private HandlerThread thread;
    private Handler worker;
    private BluetoothGatt gatt;
    private BufferedWriter output;
    private LiveStream live;
    private boolean subscribed;
    private boolean closing;
    private long sequence;

    static String recentText() {
        synchronized (recent) { return String.join("\n", recent); }
    }

    private static void append(String line) {
        synchronized (recent) {
            recent.addFirst(line);
            while (recent.size() > 80) recent.removeLast();
        }
    }

    @Override public void onCreate() {
        super.onCreate();
        thread = new HandlerThread("PixelProbeBLE");
        thread.start();
        worker = new Handler(thread.getLooper());
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(
                "probe", "投球記録", NotificationManager.IMPORTANCE_LOW));
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        if (intent == null) {
            stopSelf(id);
            return START_NOT_STICKY;
        }
        if (STOP.equals(intent.getAction())) {
            worker.post(() -> finish("受信を停止しました"));
            return START_NOT_STICKY;
        }
        if (!START.equals(intent.getAction()) || running) return START_NOT_STICKY;
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            status = "付近のデバイスの権限が必要です";
            stopSelf(id);
            return START_NOT_STICKY;
        }
        running = true;
        receiving = false;
        activeAddress = intent.getStringExtra(EXTRA_ADDRESS);
        if (activeAddress == null) activeAddress = "";
        status = "接続中の機器を確認しています";
        liveStatus = "PC転送準備中";
        hits = changes = 0;
        synchronized (recent) { recent.clear(); }
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, 1,
                new Intent(this, ProbeService.class).setAction(STOP), PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(this, "probe")
                .setContentTitle("DartsLab Pixel Probe")
                .setContentText("既存のBLE接続の通知を受信する試験")
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentIntent(open).setOngoing(true)
                .addAction(new Notification.Action.Builder(android.R.drawable.ic_menu_close_clear_cancel, "停止", stop).build())
                .build();
        startForeground(101, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        String address = intent.getStringExtra(EXTRA_ADDRESS);
        worker.post(() -> begin(address));
        return START_NOT_STICKY;
    }

    private void begin(String address) {
        try {
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            BluetoothDevice device = null;
            for (BluetoothDevice item : manager.getConnectedDevices(BluetoothProfile.GATT)) {
                if (item.getAddress().equalsIgnoreCase(address)) { device = item; break; }
            }
            if (device == null) {
                finish("ボードは未接続です。公式アプリで先に接続してください");
                return;
            }
            File folder = new File(getFilesDir(), "probe");
            if (!folder.isDirectory() && !folder.mkdirs()) throw new IOException("保存先を作れません");
            File file = File.createTempFile("pixel-" + System.currentTimeMillis() + "-", ".csv", folder);
            output = new BufferedWriter(new FileWriter(file));
            output.write("sequence,utc_epoch_ms,elapsed_realtime_ns,kind,segment,raw_hex\n");
            output.flush();
            live = new LiveStream(8765, 512, message -> liveStatus = message);
            live.start();
            status = "Pixel上の既存GATT接続へ登録中";
            gatt = device.connectGatt(this, false, callback, BluetoothDevice.TRANSPORT_LE,
                    BluetoothDevice.PHY_LE_1M_MASK, worker);
            if (gatt == null) { finish("GATTクライアントを作成できません"); return; }
            worker.postDelayed(() -> {
                if (!subscribed && !closing) finish("接続/サービス探索がタイムアウトしました");
            }, 20_000);
        } catch (Exception e) {
            finish("開始できません: " + e.getClass().getSimpleName() + " " + e.getMessage());
        }
    }

    private final BluetoothGattCallback callback = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt source, int result, int newState) {
            if (source != gatt || closing) return;
            if (result != BluetoothGatt.GATT_SUCCESS || newState == BluetoothProfile.STATE_DISCONNECTED) {
                finish("BLEが切断されました (status=" + result + ")");
                return;
            }
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                status = "サービスを探索中";
                try {
                    if (!source.discoverServices()) finish("サービス探索を開始できません");
                } catch (SecurityException e) { finish("Bluetooth権限が取り消されました"); }
            }
        }

        @Override public void onServicesDiscovered(BluetoothGatt source, int result) {
            if (source != gatt || closing) return;
            if (result != BluetoothGatt.GATT_SUCCESS) { finish("サービス探索失敗: " + result); return; }
            BluetoothGattCharacteristic characteristic = null;
            for (BluetoothGattService service : source.getServices()) {
                characteristic = service.getCharacteristic(NOTIFY);
                if (characteristic != null) break;
            }
            if (characteristic == null) { finish("既知の命中通知UUIDが見つかりません"); return; }
            int properties = characteristic.getProperties();
            if ((properties & (BluetoothGattCharacteristic.PROPERTY_NOTIFY | BluetoothGattCharacteristic.PROPERTY_INDICATE)) == 0) {
                finish("対象Characteristicは通知に対応していません"); return;
            }
            try {
                // Android側で受信先を登録するだけ。公式が設定したCCCDには触れない。
                subscribed = source.setCharacteristicNotification(characteristic, true);
                if (!subscribed) { finish("通知のローカル登録に失敗しました"); return; }
                receiving = true;
                status = "通知待ち（CCCD書き込みなし）。公式画面が正常か確認して投げてください";
            } catch (SecurityException e) { finish("Bluetooth権限が取り消されました"); }
        }

        @Override public void onCharacteristicChanged(BluetoothGatt source,
                BluetoothGattCharacteristic characteristic, byte[] value) {
            long tick = SystemClock.elapsedRealtimeNanos();
            long epoch = System.currentTimeMillis();
            if (source != gatt || closing || !NOTIFY.equals(characteristic.getUuid()) || output == null) return;
            BoardPacket decoded = BoardPacket.decode(value);
            String raw = BoardPacket.hex(value);
            try {
                output.write((++sequence) + "," + epoch + "," + tick + "," + decoded.kind
                        + "," + decoded.segment + "," + raw + "\n");
                output.flush();
            } catch (IOException e) { finish("保存失敗: " + e.getMessage()); return; }
            if (live != null) live.publish(sequence, epoch, tick, decoded, raw);
            if ("hit".equals(decoded.kind)) hits++;
            if ("change".equals(decoded.kind)) changes++;
            append(Instant.ofEpochMilli(epoch).toString() + "  "
                    + (decoded.segment.isEmpty() ? decoded.kind : decoded.segment) + "  " + raw);
        }
    };

    private void release() {
        receiving = false;
        activeAddress = "";
        if (live != null) { live.close(); live = null; }
        liveStatus = "PC転送停止";
        BluetoothGatt client = gatt;
        gatt = null;
        if (client != null) {
            try { client.close(); } catch (Exception ignored) {}
        }
        if (output != null) {
            try { output.close(); } catch (IOException e) { status += " / 保存終了エラー"; }
            output = null;
        }
    }

    private void finish(String message) {
        if (closing) return;
        closing = true;
        status = message;
        release();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override public void onDestroy() {
        worker.post(() -> {
            if (!closing) {
                closing = true;
                status = "受信を終了しました";
                release();
            }
            running = false;
            thread.quitSafely();
        });
        super.onDestroy();
    }
}
