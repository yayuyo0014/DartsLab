package jp.dartslab.probe;

/** Header crop geometry and transfer session; all recognition now happens on the PC. */
final class HeaderOcrProbe {
    static final int DEFAULT_POLL_MS = 800;
    private static final int[] POLL_OPTIONS_MS = {500, 800, 1200, 2000};
    static int[] pollOptions() { return POLL_OPTIONS_MS.clone(); }
    static int normalizePollMs(int value) {
        for (int option : POLL_OPTIONS_MS) if (option == value) return value;
        return DEFAULT_POLL_MS;
    }
    static String intervalLabel(int value) {
        return String.format(java.util.Locale.ROOT, "%.1f秒", normalizePollMs(value) / 1000.0);
    }
    static final int MAX_OCR_WIDTH = 512;
    static final double WIDTH_FRACTION = 0.21, HEIGHT_FRACTION = 0.145;
    static int cropWidth(int width) { return Math.max(1, Math.min(width, (int)Math.ceil(width * WIDTH_FRACTION))); }
    static int cropHeight(int height) { return Math.max(1, Math.min(height, (int)Math.ceil(height * HEIGHT_FRACTION))); }

    static final class Session {
        final HeaderCropStream stream;
        private final long startedAt;
        final int pollMs;
        private boolean stopped;
        private String status = "PC接続待ち";
        private long attempts, queued, failures;
        private int consecutiveFailures;
        private long latencyTotal, latencyMax;
        private String dimensions = "未計測";

        Session(long now, int pollMs, HeaderCropStream stream) {
            startedAt = now;
            this.pollMs = normalizePollMs(pollMs);
            this.stream = stream;
        }
        synchronized boolean active() { return !stopped; }
        synchronized void stop() { stopped = true; stream.close(); }
        synchronized void waiting(String reason) {
            if (active()) status = reason;
        }
        synchronized void attempt() {
            if (active()) { attempts++; status = "取得・切り抜き中"; }
        }
        synchronized void failed(String reason, boolean fatal) {
            if (!active()) return;
            failures++;
            consecutiveFailures++;
            status = reason;
            if (fatal || consecutiveFailures >= 3) {
                status += "（停止）";
                stop();
            }
        }
        synchronized void result(int display, int width, int height,
                                 int cw, int ch, long latency, boolean sent) {
            if (!active()) return;
            consecutiveFailures = 0;
            if (!sent) { status = "PC切断・画像破棄"; return; }
            queued++;
            latencyTotal += Math.max(0, latency);
            latencyMax = Math.max(latencyMax, latency);
            dimensions = "display " + display + " / 元 " + width + "×" + height + " / 転送 " + cw + "×" + ch;
            status = "切り抜き画像を送信キューに追加";
        }
        synchronized String report(long now) {
            long elapsedSeconds = Math.max(0, now - startedAt) / 1000;
            String state = active() ? "転送待機・稼働中（" + (elapsedSeconds / 60) + "分 "
                    + (elapsedSeconds % 60) + "秒 / 時間制限なし）" : "停止中";
            return state + "\n取得間隔: " + intervalLabel(pollMs) + "\n" + stream.status() + "\n" + status
                    + "\n撮影試行 " + attempts + " / 送信キュー " + queued + " / 失敗 " + failures
                    + "\n" + dimensions
                    + "\n撮影～切り抜き時間: " + (queued == 0 ? "未計測" :
                    "平均 " + latencyTotal / queued + "ms / 最大 " + latencyMax + "ms")
                    + "\nOCR・ゲーム判定はPC側で実行";
        }
    }
}
