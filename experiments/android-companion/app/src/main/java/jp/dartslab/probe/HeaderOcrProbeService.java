package jp.dartslab.probe;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.SparseArray;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import com.google.mlkit.vision.common.InputImage;
import com.google.mlkit.vision.text.TextRecognition;
import com.google.mlkit.vision.text.TextRecognizer;
import com.google.mlkit.vision.text.latin.TextRecognizerOptions;

import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;

/** Separate opt-in, bounded window OCR experiment. No recording, no image files. */
public final class HeaderOcrProbeService extends AccessibilityService {
    private static volatile HeaderOcrProbeService instance;
    private static volatile HeaderOcrProbe.Session session;
    private HandlerThread workerThread;
    private Handler worker;
    private TextRecognizer recognizer;
    private final AtomicBoolean busy = new AtomicBoolean();

    static boolean supported() { return Build.VERSION.SDK_INT >= 34; }
    static boolean connected() { return instance != null; }
    static boolean inspecting() {
        HeaderOcrProbe.Session s = session;
        return s != null && s.active(SystemClock.elapsedRealtime());
    }
    static String report() {
        HeaderOcrProbe.Session s = session;
        return (supported() ? (connected() ? "OCRユーザー補助: 接続済み" : "OCRユーザー補助: 未接続")
                : "Android 14以上が必要です") + "\n"
                + (s == null ? "検証は開始していません" : s.report(SystemClock.elapsedRealtime()));
    }

    static boolean startInspection() {
        HeaderOcrProbeService service = instance;
        if (!supported() || service == null || service.worker == null) return false;
        stopInspection();
        HeaderOcrProbe.Session next = new HeaderOcrProbe.Session(SystemClock.elapsedRealtime());
        session = next;
        if (!service.worker.post(() -> service.poll(next))) { next.stop(); return false; }
        return true;
    }
    static void stopInspection() {
        HeaderOcrProbe.Session s = session;
        if (s != null) s.stop();
    }
    static void disableInspectionService() {
        stopInspection();
        session = null;
        HeaderOcrProbeService service = instance;
        if (service != null) service.disableSelf();
    }

    @Override protected void onServiceConnected() {
        super.onServiceConnected();
        stopInspection();
        if (workerThread == null) {
            workerThread = new HandlerThread("DartsLabHeaderOCR");
            workerThread.start();
            worker = new Handler(workerThread.getLooper());
        }
        instance = this;
    }

    private boolean active(HeaderOcrProbe.Session s) {
        return instance == this && session == s && s.active(SystemClock.elapsedRealtime());
    }

    private static final class Target {
        final int windowId, displayId;
        Target(int windowId, int displayId) { this.windowId = windowId; this.displayId = displayId; }
    }

    /** Prefer a single external official window; if ambiguous, don't capture any. */
    private Target findTarget() {
        SparseArray<List<AccessibilityWindowInfo>> displays = getWindowsOnAllDisplays();
        Target external = null, internal = null;
        int externalCount = 0, internalCount = 0;
        for (int i = 0; i < displays.size(); i++) {
            int displayId = displays.keyAt(i);
            List<AccessibilityWindowInfo> windows = displays.valueAt(i);
            if (windows == null) continue;
            for (AccessibilityWindowInfo window : windows) {
                AccessibilityNodeInfo root = window.getRoot();
                if (root == null || !GameLabelProbe.isTarget(root.getPackageName())) continue;
                Target t = new Target(window.getId(), displayId);
                if (displayId == 0) { internal = t; internalCount++; }
                else { external = t; externalCount++; }
            }
        }
        if (externalCount > 0) return externalCount == 1 ? external : null;
        return internalCount == 1 ? internal : null;
    }

    private boolean stillTarget(Target target) {
        Target now = findTarget();
        return now != null && now.windowId == target.windowId && now.displayId == target.displayId;
    }

    /** Callbacks normally run on the worker. If it has exited, run cleanup inline. */
    private Executor callbackExecutor(Handler h) {
        return command -> { if (!h.post(command)) command.run(); };
    }

    private void poll(HeaderOcrProbe.Session s) {
        if (!active(s)) return;
        Handler h = worker;
        if (h == null) return;
        if (!busy.get()) {
            try {
                Target target = findTarget();
                if (target == null) {
                    s.waiting(SystemClock.elapsedRealtime(), "公式ウィンドウが見つからないか複数あります");
                } else if (busy.compareAndSet(false, true)) {
                    long began = SystemClock.elapsedRealtime();
                    s.attempt(began);
                    requestScreenshot(s, target, began, callbackExecutor(h));
                }
            } catch (RuntimeException e) {
                busy.set(false);
                s.failed(SystemClock.elapsedRealtime(), "画面取得の準備に失敗", false);
            }
        }
        if (active(s)) h.postDelayed(() -> poll(s), HeaderOcrProbe.POLL_MS);
    }

    private void requestScreenshot(HeaderOcrProbe.Session s, Target target, long began, Executor executor) {
        if (!active(s) || !supported()) {
            busy.set(false);
            return;
        }
        try {
            takeScreenshotOfWindow(target.windowId, executor, new TakeScreenshotCallback() {
                @Override public void onSuccess(ScreenshotResult screenshot) {
                    receiveScreenshot(s, target, began, executor, screenshot);
                }
                @Override public void onFailure(int errorCode) {
                    try {
                        if (active(s)) {
                            boolean secure = errorCode == ERROR_TAKE_SCREENSHOT_SECURE_WINDOW;
                            s.failed(SystemClock.elapsedRealtime(), secure
                                    ? "保護画面のため取得不可" : "ウィンドウ撮影失敗 (code " + errorCode + ")", secure);
                        }
                    } finally { busy.set(false); }
                }
            });
        } catch (RuntimeException e) {
            if (active(s)) s.failed(SystemClock.elapsedRealtime(), "ウィンドウ撮影を開始できません", false);
            busy.set(false);
        }
    }

    private void receiveScreenshot(HeaderOcrProbe.Session s, Target target, long began,
                                   Executor executor, ScreenshotResult screenshot) {
        Bitmap hardware = null, software = null, crop = null;
        boolean submitted = false;
        // The hardware buffer must be closed even if user has stopped while capture was in flight.
        try (HardwareBuffer buffer = screenshot.getHardwareBuffer()) {
            if (!active(s) || !stillTarget(target)) return;
            hardware = Bitmap.wrapHardwareBuffer(buffer, screenshot.getColorSpace());
            if (hardware == null) throw new IllegalStateException("bitmap");
            int width = hardware.getWidth(), height = hardware.getHeight();
            if (width <= height) {
                s.failed(SystemClock.elapsedRealtime(), "横長ゲーム画面ではないため取得を中止", false);
                return;
            }
            if ((long) width * height > 12_000_000L) {
                s.failed(SystemClock.elapsedRealtime(), "ウィンドウが大きすぎます（解像度を下げて再試験）", true);
                return;
            }
            // Full screenshot exists transiently in memory only. Copy for software cropping.
            software = hardware.copy(Bitmap.Config.ARGB_8888, false);
            if (software == null) throw new IllegalStateException("copy");
            int cw = HeaderOcrProbe.cropWidth(width), ch = HeaderOcrProbe.cropHeight(height);
            int outW = Math.min(cw, HeaderOcrProbe.MAX_OCR_WIDTH);
            int outH = Math.max(1, (int)Math.round(ch * (double)outW / cw));
            crop = Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888);
            new Canvas(crop).drawBitmap(software, new Rect(0, 0, cw, ch),
                    new Rect(0, 0, outW, outH), new Paint(Paint.FILTER_BITMAP_FLAG));
            software.recycle(); software = null;
            hardware.recycle(); hardware = null;
            if (!active(s)) return;
            if (recognizer == null) recognizer = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS);
            final Bitmap input = crop;
            recognizer.process(InputImage.fromBitmap(input, 0)).addOnCompleteListener(executor, task -> {
                try {
                    if (!active(s)) return;
                    if (task.isSuccessful()) {
                        // Raw OCR text stays in this callback; retain only canonical game/round.
                        HeaderOcrProbe.Reading reading = HeaderOcrProbe.parse(task.getResult().getText());
                        s.result(SystemClock.elapsedRealtime(), reading, target.displayId, width, height,
                                outW, outH, SystemClock.elapsedRealtime() - began);
                    } else s.failed(SystemClock.elapsedRealtime(), "端末内OCR失敗", false);
                } finally {
                    input.recycle();
                    busy.set(false);
                }
            });
            submitted = true;
        } catch (RuntimeException e) {
            if (active(s)) s.failed(SystemClock.elapsedRealtime(), "切り抜きまたはOCR準備に失敗", false);
        } finally {
            if (software != null) software.recycle();
            if (hardware != null) hardware.recycle();
            if (!submitted && crop != null) crop.recycle();
            if (!submitted) busy.set(false);
        }
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) { /* No event payload inspection. */ }
    @Override public void onInterrupt() { stopInspection(); }

    @Override public void onDestroy() {
        if (instance == this) { instance = null; stopInspection(); }
        Handler h = worker;
        if (h != null) h.post(() -> {
            if (recognizer != null) { recognizer.close(); recognizer = null; }
        });
        if (workerThread != null) workerThread.quitSafely();
        worker = null;
        workerThread = null;
        super.onDestroy();
    }
}
