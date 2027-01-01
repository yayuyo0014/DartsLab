package jp.dartslab.probe;

import java.text.Normalizer;
import java.util.ArrayDeque;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Header-only geometry and conservative OCR interpretation, independent of Android. */
final class HeaderOcrProbe {
    static final long DURATION_MS = 180_000L;
    static final long POLL_MS = 1200;
    static final int MAX_OCR_WIDTH = 512;
    // Derived from two owner-supplied landscape game screens: title and round label only.
    static final double WIDTH_FRACTION = 0.21;
    static final double HEIGHT_FRACTION = 0.145;
    private static final Pattern ROUND = Pattern.compile(
            "(?<![0-9])([1-9][0-9]?)\\s*/\\s*([1-9][0-9]?)\\s*ROUND\\b");

    static int cropWidth(int width) { return Math.max(1, Math.min(width, (int)Math.ceil(width * WIDTH_FRACTION))); }
    static int cropHeight(int height) { return Math.max(1, Math.min(height, (int)Math.ceil(height * HEIGHT_FRACTION))); }

    static final class Reading {
        final String game;
        final int round, maxRound;
        Reading(String game, int round, int maxRound) {
            this.game = game;
            this.round = round;
            this.maxRound = maxRound;
        }
        boolean complete() { return game != null && round > 0 && maxRound >= round; }
        String summary() {
            return (game == null ? "ゲーム名不明" : game)
                    + " / " + (round > 0 ? round + "/" + maxRound + " ROUND" : "ラウンド不明");
        }
    }

    static Reading parse(String raw) {
        if (raw == null || raw.length() > 500) return new Reading(null, 0, 0);
        String text = Normalizer.normalize(raw, Normalizer.Form.NFKC)
                .toUpperCase(Locale.ROOT).trim();
        Matcher roundMatcher = ROUND.matcher(text);
        int round = 0, max = 0;
        String title = text;
        if (roundMatcher.find()) {
            int r = Integer.parseInt(roundMatcher.group(1));
            int total = Integer.parseInt(roundMatcher.group(2));
            if (r <= total) { round = r; max = total; }
            title = text.substring(0, roundMatcher.start()).trim();
        }
        String game = GameLabelProbe.candidate(title);
        // If the round suffix was not recognized, test only whole lines, never arbitrary
        // numeric substrings. Multiple distinct candidates are ambiguous.
        if (game == null) {
            for (String line : title.split("\\R")) {
                String c = GameLabelProbe.candidate(line.trim());
                if (c == null) continue;
                if (game != null && !game.equals(c)) {
                    game = null;
                    break;
                }
                game = c;
            }
        }
        return new Reading(game, round, max);
    }

    /** Tracks diagnostic observations only. Never opens/saves a game session. */
    static final class Session {
        private final long start, deadline;
        private boolean stopped;
        private String status = "公式ゲーム画面を待っています";
        private int attempts, recognized, failures, consecutiveFailures;
        private long latencyTotal, latencyMax, lastLatency;
        private String dimensions = "未計測", lastReading = "なし", stable = "なし";
        private String previousComplete, previousObservation;
        private int repetitions;
        private final ArrayDeque<String> observations = new ArrayDeque<>();

        Session(long now) { start = now; deadline = now + DURATION_MS; }
        synchronized boolean active(long now) { return !stopped && now < deadline; }
        synchronized void stop() { stopped = true; }
        private void clearStability() { previousComplete = null; repetitions = 0; stable = "なし"; }

        synchronized void waiting(long now, String reason) {
            if (!active(now)) return;
            status = reason;
            clearStability();
        }

        synchronized void attempt(long now) {
            if (!active(now)) return;
            attempts++;
            status = "取得・OCR中";
        }

        synchronized void failed(long now, String reason, boolean fatal) {
            if (!active(now)) return;
            failures++;
            consecutiveFailures++;
            status = reason;
            clearStability();
            if (fatal || consecutiveFailures >= 3) {
                stopped = true;
                status += "（安全のため停止）";
            }
        }

        synchronized void result(long now, Reading reading, int displayId, int w, int h,
                                 int cropW, int cropH, long latencyMs) {
            if (!active(now)) return;
            recognized++;
            consecutiveFailures = 0;
            lastLatency = Math.max(0, latencyMs);
            latencyTotal += lastLatency;
            latencyMax = Math.max(latencyMax, lastLatency);
            dimensions = "display " + displayId + " / 元 " + w + "×" + h
                    + " / OCR " + cropW + "×" + cropH;
            status = "取得成功";
            lastReading = reading.summary();
            if (reading.complete()) {
                if (lastReading.equals(previousComplete)) repetitions++;
                else { previousComplete = lastReading; repetitions = 1; stable = "なし"; }
                if (repetitions >= 2) stable = lastReading;
            } else clearStability();
            if (!lastReading.equals(previousObservation)) {
                observations.addLast(String.format(Locale.ROOT, "T+%.1fs %s",
                        (now - start) / 1000.0, lastReading));
                if (observations.size() > 12) observations.removeFirst();
                previousObservation = lastReading;
            }
        }

        synchronized String report(long now) {
            String state = active(now) ? "検証中（残り " + ((deadline - now + 999) / 1000) + "秒）" : "停止中";
            return state + "\n" + status
                    + "\n撮影試行 " + attempts + " / OCR成功 " + recognized + " / 失敗 " + failures
                    + "\n" + dimensions
                    + "\n直近の読み取り: " + lastReading
                    + "\n2回連続確認: " + stable
                    + "\n取得～OCR完了時間: "
                    + (recognized == 0 ? "未計測" : "直近 " + lastLatency + "ms / 平均 "
                    + latencyTotal / recognized + "ms / 最大 " + latencyMax + "ms")
                    + "\n読み取りの変化（最新12件）:\n"
                    + (observations.isEmpty() ? "なし" : String.join("\n", observations));
        }
    }
}
