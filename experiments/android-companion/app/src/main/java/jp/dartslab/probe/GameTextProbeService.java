package jp.dartslab.probe;

import android.accessibilityservice.AccessibilityService;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.SparseArray;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/** Optional, bounded UI semantics experiment. No screen capture or injected actions. */
public final class GameTextProbeService extends AccessibilityService {
    private static final int MAX_NODES = 200;
    private static final int MAX_DEPTH = 30;
    private static final long INTERVAL_MS = 1500;
    private static volatile GameTextProbeService instance;
    private static volatile GameLabelProbe.Session session;
    private HandlerThread workerThread;
    private Handler worker;

    static boolean connected() { return instance != null; }
    static boolean inspecting() {
        GameLabelProbe.Session current = session;
        return current != null && current.active(SystemClock.elapsedRealtime());
    }
    static String report() {
        GameLabelProbe.Session current = session;
        return (connected() ? "ユーザー補助: 接続済み" : "ユーザー補助: 未接続")
                + "\n" + (current == null ? "検証は開始していません" : current.report(SystemClock.elapsedRealtime()));
    }
    static boolean startInspection() {
        GameTextProbeService service = instance;
        if (service == null || service.worker == null) return false;
        stopInspection();
        GameLabelProbe.Session next = new GameLabelProbe.Session(SystemClock.elapsedRealtime());
        session = next;
        if (!service.worker.post(() -> service.poll(next))) {
            next.stop();
            return false;
        }
        return true;
    }
    static void stopInspection() {
        GameLabelProbe.Session current = session;
        if (current != null) current.stop();
    }
    static void clearInspection() {
        stopInspection();
        session = null;
    }
    static void disableInspectionService() {
        clearInspection();
        GameTextProbeService service = instance;
        if (service != null) service.disableSelf();
    }

    @Override protected void onServiceConnected() {
        super.onServiceConnected();
        stopInspection(); // permission or process restart is never consent to begin a scan
        if (workerThread == null) {
            workerThread = new HandlerThread("DartsLabGameTextProbe");
            workerThread.start();
            worker = new Handler(workerThread.getLooper());
        }
        instance = this;
    }

    private boolean active(GameLabelProbe.Session current) {
        return instance == this && session == current && current.active(SystemClock.elapsedRealtime());
    }

    private void poll(GameLabelProbe.Session current) {
        if (!active(current)) return;
        try {
            scanWindows(current);
        } catch (RuntimeException ex) {
            // Do not persist framework errors, which can include window text.
            current.scanError(SystemClock.elapsedRealtime());
        }
        Handler h = worker;
        if (h != null && active(current)) h.postDelayed(() -> poll(current), INTERVAL_MS);
    }

    private void scanWindows(GameLabelProbe.Session current) {
        SparseArray<List<AccessibilityWindowInfo>> displays = getWindowsOnAllDisplays();
        int targetCount = 0, nullRoots = 0;
        StringBuilder summary = new StringBuilder();
        Set<String> found = new LinkedHashSet<>();
        for (int i = 0; i < displays.size() && active(current); i++) {
            List<AccessibilityWindowInfo> windows = displays.valueAt(i);
            if (windows == null) continue;
            for (AccessibilityWindowInfo window : windows) {
                if (!active(current)) break;
                AccessibilityNodeInfo root = window.getRoot();
                if (root == null) { nullRoots++; continue; }
                // No reading text, descriptions, or children of unrelated windows.
                if (!GameLabelProbe.isTarget(root.getPackageName())) continue;
                targetCount++;
                ScanStats stats = new ScanStats();
                visit(root, 0, stats, current);
                found.addAll(stats.candidates);
                if (summary.length() > 0) summary.append(" | ");
                summary.append("display ").append(displays.keyAt(i))
                        .append(": ノード ").append(stats.nodes)
                        .append(" / 文字あり ").append(stats.textNodes)
                        .append(" / 候補 ").append(stats.candidates.isEmpty() ? "なし" : String.join(", ", stats.candidates));
                if (stats.limited) summary.append("（上限あり）");
            }
        }
        if (active(current)) current.scan(SystemClock.elapsedRealtime(), displays.size(), nullRoots,
                targetCount, summary.toString(), found);
    }

    private static final class ScanStats {
        int visits, nodes, textNodes;
        boolean limited;
        final Set<String> candidates = new LinkedHashSet<>();
    }

    private void visit(AccessibilityNodeInfo node, int depth, ScanStats stats, GameLabelProbe.Session current) {
        if (!active(current)) return;
        if (stats.visits >= MAX_NODES) { stats.limited = true; return; }
        stats.visits++;
        if (depth >= MAX_DEPTH) { stats.limited = true; return; }
        if (node == null) return;
        if (!GameLabelProbe.isTarget(node.getPackageName())) return;
        stats.nodes++;
        // Inspect only publicly exposed accessibility labels, never editable/password fields.
        if (!node.isPassword() && !node.isEditable()) {
            CharSequence text = node.getText(), desc = node.getContentDescription();
            if (GameLabelProbe.hasLabel(text) || GameLabelProbe.hasLabel(desc)) stats.textNodes++;
            add(stats.candidates, text);
            add(stats.candidates, desc);
        }
        for (int i = 0, count = node.getChildCount(); i < count && active(current); i++) {
            if (stats.visits >= MAX_NODES) { stats.limited = true; break; }
            visit(node.getChild(i), depth + 1, stats, current);
        }
    }

    private static void add(Set<String> found, CharSequence value) {
        String candidate = GameLabelProbe.candidate(value);
        if (candidate != null) found.add(candidate);
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        GameLabelProbe.Session current = session;
        if (current == null || !active(current) || event == null
                || !GameLabelProbe.isTarget(event.getPackageName())) return;
        // Count official events only. The polling worker, not event callbacks, reads UI labels.
        // Do not access event text/source: it might represent a user's input.
        current.event(SystemClock.elapsedRealtime());
    }

    @Override public void onInterrupt() { stopInspection(); }

    @Override public void onDestroy() {
        if (instance == this) {
            instance = null;
            stopInspection();
        }
        if (workerThread != null) workerThread.quitSafely();
        worker = null;
        workerThread = null;
        super.onDestroy();
    }
}
