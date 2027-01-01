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
import java.util.concurrent.atomic.AtomicInteger;

/** Optional, bounded UI semantics experiment. No screen capture or injected actions. */
public final class GameTextProbeService extends AccessibilityService {
    private static final int MAX_NODES = 200;
    private static final int MAX_DEPTH = 30;
    private static final int MAX_STRUCTURES = 16;
    private static final int MAX_PENDING_EVENTS = 8;
    private static final long INTERVAL_MS = 1500;
    private static volatile GameTextProbeService instance;
    private static volatile GameLabelProbe.Session session;
    private HandlerThread workerThread;
    private Handler worker;
    private final AtomicInteger pendingEvents = new AtomicInteger();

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
                        .append(" / IDあり ").append(stats.idNodes)
                        .append(" / click可能 ").append(stats.clickableNodes)
                        .append(" / 候補 ").append(stats.candidates.isEmpty() ? "なし" : String.join(", ", stats.candidates));
                if (stats.limited) summary.append("（探索上限あり）");
                if (!stats.structures.isEmpty()) {
                    summary.append("\n  ").append(String.join("\n  ", stats.structures));
                    if (stats.structuresLimited) summary.append("\n  （構造表示上限あり）");
                }
            }
        }
        if (active(current)) current.scan(SystemClock.elapsedRealtime(), displays.size(), nullRoots,
                targetCount, summary.toString(), found);
    }

    private static final class ScanStats {
        int visits, nodes, textNodes, idNodes, clickableNodes;
        boolean limited, structuresLimited;
        final Set<String> structures = new LinkedHashSet<>();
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
        int childCount = node.getChildCount();
        String id = GameLabelProbe.resourceId(node.getViewIdResourceName());
        boolean clickable = node.isClickable();
        if (id != null) stats.idNodes++;
        if (clickable) stats.clickableNodes++;
        String structure = GameLabelProbe.describeNode(node.getClassName(), id, clickable, childCount);
        if (stats.structures.size() < MAX_STRUCTURES || stats.structures.contains(structure)) {
            stats.structures.add(structure);
        } else stats.structuresLimited = true;
        // Inspect only publicly exposed accessibility labels, never editable/password fields.
        if (!node.isPassword() && !node.isEditable()) {
            CharSequence text = node.getText(), desc = node.getContentDescription();
            if (GameLabelProbe.hasLabel(text) || GameLabelProbe.hasLabel(desc)) stats.textNodes++;
            add(stats.candidates, text);
            add(stats.candidates, desc);
        }
        for (int i = 0; i < childCount && active(current); i++) {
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
        final long observedAt = SystemClock.elapsedRealtime();
        GameLabelProbe.EventType type = switch (event.getEventType()) {
            case AccessibilityEvent.TYPE_VIEW_CLICKED -> GameLabelProbe.EventType.CLICK;
            case AccessibilityEvent.TYPE_VIEW_SELECTED -> GameLabelProbe.EventType.SELECT;
            case AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED -> GameLabelProbe.EventType.WINDOW_STATE;
            case AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED -> GameLabelProbe.EventType.CONTENT_CHANGE;
            default -> GameLabelProbe.EventType.OTHER;
        };
        current.event(observedAt, type);
        // Frequent content updates are counted only. For clicks/select/window transitions,
        // inspect a short-lived copy's structural source on the worker, never its text.
        if (!type.inspectSource()) return;
        Handler h = worker;
        if (h == null || pendingEvents.incrementAndGet() > MAX_PENDING_EVENTS) {
            if (h != null) pendingEvents.decrementAndGet();
            current.skippedSource(observedAt);
            return;
        }
        final AccessibilityEvent copy = AccessibilityEvent.obtain(event);
        if (!h.post(() -> {
            try { inspectEventSource(current, observedAt, type, copy); }
            finally { copy.recycle(); pendingEvents.decrementAndGet(); }
        })) {
            copy.recycle();
            pendingEvents.decrementAndGet();
            current.skippedSource(observedAt);
        }
    }

    private void inspectEventSource(GameLabelProbe.Session current, long observedAt,
                                    GameLabelProbe.EventType type, AccessibilityEvent event) {
        if (!active(current) || !GameLabelProbe.isTarget(event.getPackageName())) return;
        String detail;
        try {
            AccessibilityNodeInfo source = event.getSource();
            if (source == null) detail = "sourceなし";
            else if (!GameLabelProbe.isTarget(source.getPackageName())) detail = "source対象外";
            else detail = GameLabelProbe.describeNode(source.getClassName(), source.getViewIdResourceName(),
                    source.isClickable(), source.getChildCount());
        } catch (RuntimeException ex) {
            detail = "source取得失敗";
        }
        if (active(current)) current.eventSource(SystemClock.elapsedRealtime(), observedAt, type,
                event.getClassName(), detail);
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
