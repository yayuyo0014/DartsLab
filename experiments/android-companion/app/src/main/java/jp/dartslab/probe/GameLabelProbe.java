package jp.dartslab.probe;

import java.text.Normalizer;
import java.util.ArrayDeque;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;

/** Deliberately narrow allowlist: candidates are evidence, never a confirmed game mode. */
final class GameLabelProbe {
    static final String TARGET = "com.dartslive.dlhome";
    static final long DURATION_MS = 180_000L;
    private static final Set<String> START_SCORES =
            Set.of("301", "501", "701", "901", "1101", "1501");

    static boolean isTarget(CharSequence packageName) {
        return packageName != null && TARGET.contentEquals(packageName);
    }

    static String candidate(CharSequence label) {
        if (label == null || label.length() > 80) return null;
        String key = Normalizer.normalize(label, Normalizer.Form.NFKC)
                .toUpperCase(Locale.ROOT)
                .replaceAll("[\\s\\p{Z}\\-'’_/]+", "");
        if (START_SCORES.contains(key)) return key;
        for (String score : START_SCORES) {
            if (key.equals("01" + score) || key.equals("ZEROONE" + score)
                    || key.equals("ゼロワン" + score)) return "01 " + score;
        }
        return switch (key) {
            case "01", "ZEROONE", "ゼロワン" -> "01";
            case "COUNTUP", "カウントアップ" -> "COUNT-UP";
            case "EAGLESEYE", "イーグルスアイ" -> "EAGLE'S EYE";
            case "CRICKET", "クリケット", "STANDARDCRICKET", "スタンダードクリケット" -> "CRICKET";
            default -> null;
        };
    }

    static boolean hasLabel(CharSequence value) {
        return value != null && value.length() > 0;
    }

    /** Resource IDs and class names are structural metadata, not labels or user input.
     *  Reject arbitrary strings, malformed names and overly long identifiers. */
    static String resourceId(String value) {
        return value != null && value.length() <= 160
                && value.matches("[A-Za-z0-9_.]+:id/[A-Za-z0-9_.$]+") ? value : null;
    }

    static String className(CharSequence value) {
        if (value == null || value.length() > 160) return null;
        String name = value.toString();
        return name.matches("[A-Za-z_$][A-Za-z0-9_.$]*") ? name : null;
    }

    static String describeNode(CharSequence clazz, String id, boolean clickable, int children) {
        String safeClass = className(clazz), safeId = resourceId(id);
        return "class=" + (safeClass == null ? "なし" : safeClass)
                + " / id=" + (safeId == null ? "なし" : safeId)
                + " / click=" + (clickable ? "有" : "無") + " / children=" + Math.max(0, children);
    }

    enum EventType {
        CLICK, SELECT, WINDOW_STATE, CONTENT_CHANGE, OTHER;
        boolean inspectSource() { return this == CLICK || this == SELECT || this == WINDOW_STATE; }
    }

    /** In-memory diagnostic only. All updates are guarded by the session deadline.
     *  Store counts, allowlisted tokens, validated structural metadata and display IDs, not raw UI text. */
    static final class Session {
        private final long startedAt, deadline;
        private boolean stopped;
        private int snapshots, events, matchedRoots;
        private final int[] eventCounts = new int[EventType.values().length];
        private int sourceReadsSkipped;
        private final ArrayDeque<String> sourceEvents = new ArrayDeque<>();
        private String lastScan = "まだ取得していません";
        private String lastTarget = "未検出";
        private final LinkedHashSet<String> candidates = new LinkedHashSet<>();
        private final ArrayDeque<String> distinctTargetScans = new ArrayDeque<>();
        private String previousTargetScan;

        Session(long now) { startedAt = now; deadline = now + DURATION_MS; }

        synchronized boolean active(long now) { return !stopped && now < deadline; }
        synchronized void stop() { stopped = true; }

        synchronized void scan(long now, int displays, int nullRoots, int targetRoots,
                               String targetSummary, Set<String> found) {
            if (!active(now)) return;
            snapshots++;
            lastScan = "表示先 " + displays + " / 公式ルート " + targetRoots
                    + " / rootなし " + nullRoots;
            if (targetRoots > 0) {
                matchedRoots += targetRoots;
                lastTarget = targetSummary;
                candidates.addAll(found);
                if (!targetSummary.equals(previousTargetScan)) {
                    distinctTargetScans.addLast(targetSummary);
                    if (distinctTargetScans.size() > 8) distinctTargetScans.removeFirst();
                    previousTargetScan = targetSummary;
                }
            }
        }

        synchronized void scanError(long now) {
            if (active(now)) lastScan = "UI取得に失敗（次回再試行）";
        }

        synchronized void event(long now, EventType type) {
            if (!active(now)) return;
            events++;
            eventCounts[type.ordinal()]++;
        }

        synchronized void skippedSource(long now) {
            if (active(now)) sourceReadsSkipped++;
        }

        synchronized void eventSource(long now, long observedAt, EventType type,
                                      CharSequence eventClass, String sourceDescription) {
            if (!active(now) || observedAt < startedAt || observedAt >= deadline || !type.inspectSource()) return;
            String safeEventClass = className(eventClass);
            sourceEvents.addLast(String.format(Locale.ROOT, "T+%.1fs %s class=%s → %s",
                    (observedAt - startedAt) / 1000.0, type.name(),
                    safeEventClass == null ? "なし" : safeEventClass, sourceDescription));
            if (sourceEvents.size() > 16) sourceEvents.removeFirst();
        }

        private String eventBreakdown() {
            return "CLICK " + eventCounts[EventType.CLICK.ordinal()]
                    + " / SELECT " + eventCounts[EventType.SELECT.ordinal()]
                    + " / WINDOW " + eventCounts[EventType.WINDOW_STATE.ordinal()]
                    + " / CONTENT " + eventCounts[EventType.CONTENT_CHANGE.ordinal()]
                    + " / OTHER " + eventCounts[EventType.OTHER.ordinal()];
        }

        synchronized String report(long now) {
            String state = active(now) ? "検証中（残り " + ((deadline - now + 999) / 1000) + "秒）" : "停止中";
            return state + "\n取得回数 " + snapshots + " / 公式イベント " + events + " / 公式ルート累計 " + matchedRoots
                    + "\nイベント内訳: " + eventBreakdown()
                    + "\nイベント発生元（最新16件・省略 " + sourceReadsSkipped + "件）:\n"
                    + (sourceEvents.isEmpty() ? "なし" : String.join("\n", sourceEvents))
                    + "\n直近: " + lastScan + "\n最後の公式画面: " + lastTarget
                    + "\nゲーム名候補: " + (candidates.isEmpty() ? "なし" : String.join(", ", candidates))
                    + "\n公式画面の変化（最新8件）:\n"
                    + (distinctTargetScans.isEmpty() ? "なし" : String.join("\n", distinctTargetScans));
        }
    }
}
