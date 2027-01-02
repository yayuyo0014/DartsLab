package jp.dartslab.probe;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.Intent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.widget.ArrayAdapter;
import android.widget.AdapterView;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;

/** Minimal test UI. The official app can remain on the Pixel's external display. */
public final class MainActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final List<BluetoothDevice> devices = new ArrayList<>();
    private TextView status, liveStatus, count, log, listHint, gameTextStatus, ocrStatus, pcLaunchStatus;
    private Button refresh, start, stop, export, startGameText, stopGameText, startOcr, stopOcr, allowPc;
    private Spinner choice, ocrIntervalChoice;
    private final int[] ocrIntervals = HeaderOcrProbe.pollOptions();
    private static final String OCR_PREFS = "ocr_transfer", OCR_INTERVAL = "poll_ms";
    private File exportFile;
    private static final int PERMISSION = 10, EXPORT = 11;

    private final Runnable poll = new Runnable() {
        @Override public void run() {
            render();
            ui.postDelayed(this, 250);
        }
    };

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(16), dp(16), dp(16), dp(16));
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            var bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(dp(16)+bars.left, dp(16)+bars.top, dp(16)+bars.right, dp(16)+bars.bottom);
            return insets;
        });
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(root);
        setContentView(scroll);
        TextView title = text(root, "DartsLab Pixel Probe", 26);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text(root, "公式アプリは接続したまま、Pixelの既存Bluetooth接続から命中通知を取得します。", 14);
        status = text(root, "", 16);
        liveStatus = text(root, "", 14);
        refresh = button(root, "接続済みの機器を更新", this::checkPermissionAndList);
        listHint = text(root, "", 14);
        choice = new Spinner(this);
        root.addView(choice, new LinearLayout.LayoutParams(-1, dp(56)));
        start = button(root, "通知だけ受信する", this::startProbe);
        stop = button(root, "受信を停止", () -> {
            PcLaunchActivity.releaseBleOwnership();
            startService(new Intent(this, ProbeService.class).setAction(ProbeService.STOP));
        });
        TextView pcHeading = text(root, "PC一括起動（初回設定）", 18);
        pcHeading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        pcLaunchStatus = text(root, "", 14);
        allowPc = button(root, "PC一括起動を許可（選択中のボード）", this::approvePc);
        button(root, "PC一括起動の許可を取り消す", () -> {
            PcLaunchActivity.prefs(this).edit().remove(PcLaunchActivity.ADDRESS).apply();
            PcLaunchActivity.stopOwned(this);
            render();
        });
        count = text(root, "", 20);
        export = button(root, "最新CSVを書き出す", this::exportLatest);
        TextView ocrHeading = text(root, "PC OCR用画像転送テスト", 18);
        ocrHeading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text(root, "公式ウィンドウの左上と、白い演出バーがある場合だけ中央の文字部分をUSB経由でPCに送ります。スマホでOCRせず、画像はファイル保存しません。PC未接続時は撮影しません。", 14);
        button(root, "PC画像転送のユーザー補助設定を開く", () ->
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        text(root, "画像取得間隔（停止中に変更）", 14);
        ocrIntervalChoice = new Spinner(this);
        String[] intervalLabels = new String[ocrIntervals.length];
        int savedInterval = HeaderOcrProbe.normalizePollMs(getSharedPreferences(OCR_PREFS, MODE_PRIVATE)
                .getInt(OCR_INTERVAL, HeaderOcrProbe.DEFAULT_POLL_MS));
        int savedIndex = 0;
        for (int i = 0; i < ocrIntervals.length; i++) {
            intervalLabels[i] = HeaderOcrProbe.intervalLabel(ocrIntervals[i])
                    + (ocrIntervals[i] == HeaderOcrProbe.DEFAULT_POLL_MS ? "（標準）" : "");
            if (ocrIntervals[i] == savedInterval) savedIndex = i;
        }
        ArrayAdapter<String> intervalAdapter = new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_item, intervalLabels);
        intervalAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        ocrIntervalChoice.setAdapter(intervalAdapter);
        ocrIntervalChoice.setSelection(savedIndex);
        ocrIntervalChoice.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> parent, android.view.View view, int position, long id) {
                getSharedPreferences(OCR_PREFS, MODE_PRIVATE).edit()
                        .putInt(OCR_INTERVAL, selectedInterval()).apply();
            }
            @Override public void onNothingSelected(AdapterView<?> parent) {}
        });
        root.addView(ocrIntervalChoice, new LinearLayout.LayoutParams(-1, dp(56)));
        startOcr = button(root, "PC画像転送開始", () -> {
            int pollMs = selectedInterval();
            new android.app.AlertDialog.Builder(this)
                    .setTitle("PCへの切り抜き画像転送")
                    .setMessage("公式アプリのウィンドウを約" + HeaderOcrProbe.intervalLabel(pollMs)
                            + "間隔で一時取得し、左上と白い演出バー（ある時のみ）の小さな画像を所有PCへUSB転送します。"
                            + "PC側でOCRし、画像は保存しません。時間制限はなく、手動停止または保護画面・連続失敗などで終了します。"
                            + "PC未接続時は撮影せず、停止していなければ再接続後に再開します。使用後は「PC画像転送を停止」を押してください。")
                    .setNegativeButton("キャンセル", null)
                    .setPositiveButton("検証開始", (dialog, which) -> {
                        PcLaunchActivity.releaseOcrOwnership();
                        GameTextProbeService.stopInspection();
                        if (!HeaderOcrProbeService.startInspection(pollMs)) toast("PC画像転送のユーザー補助を有効にしてください");
                        render();
                    }).show();
        });
        stopOcr = button(root, "PC画像転送を停止", () -> {
            PcLaunchActivity.releaseOcrOwnership();
            HeaderOcrProbeService.stopInspection();
            render();
        });
        button(root, "PC画像転送結果をコピー", () -> {
            ClipboardManager clipboard = getSystemService(ClipboardManager.class);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("DartsLab OCR検証", HeaderOcrProbeService.report()));
                toast("PC画像転送結果をコピーしました");
            }
        });
        button(root, "PC画像転送のユーザー補助を無効化", () -> {
            PcLaunchActivity.releaseOcrOwnership();
            HeaderOcrProbeService.disableInspectionService();
            render();
        });
        ocrStatus = text(root, "", 14);
        TextView gameHeading = text(root, "ゲーム名取得テスト", 18);
        gameHeading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text(root, "文字情報・ボタンID・クリックイベントを3分間検証します。公式アプリのゲーム選択・開始を試してください。画像・個人情報の記録、PCへの送信はしません。", 14);
        button(root, "ユーザー補助の設定を開く", () ->
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        startGameText = button(root, "ボタンIDの検証開始（3分）", () -> {
            if (!GameTextProbeService.startInspection()) toast("ユーザー補助を有効にしてください");
            render();
        });
        stopGameText = button(root, "検証を停止", () -> {
            GameTextProbeService.stopInspection();
            render();
        });
        button(root, "検証結果をコピー", () -> {
            ClipboardManager clipboard = getSystemService(ClipboardManager.class);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("DartsLab UI検証", GameTextProbeService.report()));
                toast("検証結果をコピーしました");
            }
        });
        button(root, "検証結果を消去", () -> {
            GameTextProbeService.clearInspection();
            render();
        });
        button(root, "ユーザー補助を無効化", () -> {
            GameTextProbeService.disableInspectionService();
            render();
        });
        gameTextStatus = text(root, "", 14);
        TextView heading = text(root, "受信ログ（最新80件）", 18);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        log = text(root, "", 14);
        log.setTypeface(Typeface.MONOSPACE);
        if (state != null && state.containsKey("exportPath")) {
            exportFile = new File(state.getString("exportPath"));
        }
        checkPermissionAndList();
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (exportFile != null) out.putString("exportPath", exportFile.getAbsolutePath());
    }

    @Override protected void onStart() { super.onStart(); ui.post(poll); }
    @Override protected void onStop() { ui.removeCallbacks(poll); super.onStop(); }

    private TextView text(LinearLayout root, String value, int sp) {
        TextView v = new TextView(this);
        v.setText(value);
        v.setTextSize(sp);
        v.setPadding(0, dp(8), 0, dp(8));
        root.addView(v, new LinearLayout.LayoutParams(-1, ViewGroup.LayoutParams.WRAP_CONTENT));
        return v;
    }

    private Button button(LinearLayout root, String label, Runnable action) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(v -> action.run());
        root.addView(b, new LinearLayout.LayoutParams(-1, ViewGroup.LayoutParams.WRAP_CONTENT));
        return b;
    }

    private void checkPermissionAndList() {
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.BLUETOOTH_CONNECT,
                    Manifest.permission.POST_NOTIFICATIONS}, PERMISSION);
        } else listConnected();
    }

    @Override public void onRequestPermissionsResult(int req, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(req, permissions, results);
        if (req == PERMISSION) listConnected();
    }

    private void listConnected() {
        devices.clear();
        List<String> names = new ArrayList<>();
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            listHint.setText("付近のデバイスの権限が必要です");
        } else {
            try {
                BluetoothManager manager = getSystemService(BluetoothManager.class);
                for (BluetoothDevice d : manager.getConnectedDevices(BluetoothProfile.GATT)) {
                    devices.add(d);
                }
                devices.sort(Comparator.comparing(d -> {
                    String name = d.getName();
                    return name != null && name.toUpperCase(java.util.Locale.ROOT).contains("DARTSLIVE") ? 0 : 1;
                }));
                for (BluetoothDevice d : devices) {
                    String name = d.getName();
                    names.add((name == null ? "名称不明" : name) + " / " + d.getAddress());
                }
                listHint.setText(devices.isEmpty()
                        ? "接続済みGATTなし。公式アプリでボードに接続して更新してください。"
                        : "自分のDARTSLIVE HOMEだけを選んでください。");
            } catch (Exception e) {
                devices.clear(); names.clear();
                listHint.setText("機器一覧取得失敗: " + e.getMessage());
            }
        }
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_item, names);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        choice.setAdapter(adapter);
        render();
    }

    private void startProbe() {
        int index = choice.getSelectedItemPosition();
        if (ProbeService.running || index < 0 || index >= devices.size()) return;
        BluetoothDevice d = devices.get(index);
        new android.app.AlertDialog.Builder(this)
                .setMessage("選択した機器が自分のDARTSLIVE HOMEで、公式アプリから接続済みですか？")
                .setNegativeButton("キャンセル", null)
                .setPositiveButton("はい、受信開始", (dialog, which) -> {
                    try {
                        PcLaunchActivity.releaseBleOwnership();
                        startForegroundService(new Intent(this, ProbeService.class)
                                .setAction(ProbeService.START)
                                .putExtra(ProbeService.EXTRA_ADDRESS, d.getAddress()));
                    } catch (Exception e) { toast("開始失敗: " + e.getMessage()); }
                }).show();
    }

    private void approvePc() {
        int index = choice.getSelectedItemPosition();
        if (index < 0 || index >= devices.size()) return;
        BluetoothDevice selected = devices.get(index);
        String address = selected.getAddress();
        new android.app.AlertDialog.Builder(this)
                .setTitle("PCからの一括起動を許可")
                .setMessage("選択中の自分のDARTSLIVE HOME（" + address + "）を登録します。"
                        + "\n\n今後、USBデバッグ許可済みのPCで「プレイ開始」を押すと公式アプリの左上と必要な演出バーだけをPCへ転送できます。\n"
                        + "投球通知は公式アプリでボードに接続した後に「投球通知を受信開始」を押した時だけ登録ボードの既存接続から受信します。"
                        + "画像は保存せず、PC未接続時は撮影しません。ユーザー補助・Bluetooth権限は必要です。"
                        + "いつでもこの画面から取り消せます。")
                .setNegativeButton("キャンセル", null)
                .setPositiveButton("許可する", (dialog, which) -> {
                    PcLaunchActivity.prefs(this).edit().putString(PcLaunchActivity.ADDRESS, address).apply();
                    render();
                }).show();
    }

    private File newestFile() {
        File[] files = new File(getFilesDir(), "probe").listFiles(
                (dir, name) -> name.startsWith("pixel-") && name.endsWith(".csv"));
        if (files == null || files.length == 0) return null;
        return Arrays.stream(files).max(Comparator.comparingLong(File::lastModified)).orElse(null);
    }

    private int selectedInterval() {
        int index = ocrIntervalChoice.getSelectedItemPosition();
        return index >= 0 && index < ocrIntervals.length ? ocrIntervals[index] : HeaderOcrProbe.DEFAULT_POLL_MS;
    }

    private void render() {
        status.setText(ProbeService.status);
        liveStatus.setText(ProbeService.liveStatus);
        count.setText("命中 " + ProbeService.hits + "   /   CHANGE " + ProbeService.changes);
        log.setText(ProbeService.recentText());
        boolean active = ProbeService.running;
        refresh.setEnabled(!active);
        choice.setEnabled(!active);
        start.setEnabled(!active && !devices.isEmpty());
        stop.setEnabled(active);
        allowPc.setEnabled(!devices.isEmpty()
                && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED);
        pcLaunchStatus.setText(PcLaunchActivity.prefs(this).getString(PcLaunchActivity.ADDRESS, "").isEmpty()
                ? "未許可：PC一括起動を使う場合のみ自分の接続済みボードを登録"
                : "登録済み：PCのプレイ開始から起動できます");
        export.setEnabled(!active && newestFile() != null);
        boolean ocrInspecting = HeaderOcrProbeService.inspecting();
        startOcr.setEnabled(HeaderOcrProbeService.supported() && HeaderOcrProbeService.connected() && !ocrInspecting);
        stopOcr.setEnabled(ocrInspecting);
        ocrIntervalChoice.setEnabled(!ocrInspecting);
        String ocrReport = HeaderOcrProbeService.report();
        if (!ocrReport.contentEquals(ocrStatus.getText())) ocrStatus.setText(ocrReport);
        boolean inspecting = GameTextProbeService.inspecting();
        startGameText.setEnabled(GameTextProbeService.connected() && !inspecting && !ocrInspecting);
        stopGameText.setEnabled(inspecting);
        String report = GameTextProbeService.report();
        if (!report.contentEquals(gameTextStatus.getText())) gameTextStatus.setText(report);
    }

    private void exportLatest() {
        if (ProbeService.running) return;
        exportFile = newestFile();
        if (exportFile == null) { toast("保存済みのログがありません"); return; }
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType("text/csv")
                .putExtra(Intent.EXTRA_TITLE, exportFile.getName());
        startActivityForResult(intent, EXPORT);
    }

    @Override protected void onActivityResult(int req, int result, Intent data) {
        super.onActivityResult(req, result, data);
        if (req != EXPORT || result != RESULT_OK || data == null || data.getData() == null
                || exportFile == null) return;
        File source = exportFile;
        Uri target = data.getData();
        new Thread(() -> {
            try (FileInputStream in = new FileInputStream(source);
                 OutputStream out = getContentResolver().openOutputStream(target, "w")) {
                if (out == null) throw new java.io.IOException("保存先を開けません");
                in.transferTo(out);
                runOnUiThread(() -> toast("CSVを保存しました"));
            } catch (Exception e) {
                runOnUiThread(() -> toast("書き出し失敗: " + e.getMessage()));
            }
        }, "PixelProbeExport").start();
    }

    private void toast(String message) { Toast.makeText(this, message, Toast.LENGTH_LONG).show(); }
}
