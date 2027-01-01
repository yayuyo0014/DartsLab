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

    /** In-memory diagnostic only. All updates are guarded by the session deadline.
     *  Store counts, canonical allowlisted tokens and display IDs, not raw UI text. */
    static final class Session {
        private final long deadline;
        private boolean stopped;
        private int snapshots, events, matchedRoots;
        private String lastScan = "まだ取得していません";
        private String lastTarget = "未検出";
        private final LinkedHashSet<String> candidates = new LinkedHashSet<>();
        private final ArrayDeque<String> distinctTargetScans = new ArrayDeque<>();
        private String previousTargetScan;

        Session(long now) { deadline = now + DURATION_MS; }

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

        synchronized void event(long now) {
            if (active(now)) events++;
        }

        synchronized String report(long now) {
            String state = active(now) ? "検証中（残り " + ((deadline - now + 999) / 1000) + "秒）" : "停止中";
            return state + "\n取得回数 " + snapshots + " / 公式イベント " + events + " / 公式ルート累計 " + matchedRoots
                    + "\n直近: " + lastScan + "\n最後の公式画面: " + lastTarget
                    + "\nゲーム名候補: " + (candidates.isEmpty() ? "なし" : String.join(", ", candidates))
                    + "\n公式画面の変化（最新8件）:\n"
                    + (distinctTargetScans.isEmpty() ? "なし" : String.join("\n", distinctTargetScans));
        }
    }
}
