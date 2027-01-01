package jp.dartslab.probe;

/** Header crop geometry and transfer session; all recognition now happens on the PC. */
final class HeaderOcrProbe {
    static final long DURATION_MS = 180_000L, POLL_MS = 1200;
    static final int MAX_OCR_WIDTH = 512;
    static final double WIDTH_FRACTION = 0.21, HEIGHT_FRACTION = 0.145;
    static int cropWidth(int width) { return Math.max(1, Math.min(width, (int)Math.ceil(width * WIDTH_FRACTION))); }
    static int cropHeight(int height) { return Math.max(1, Math.min(height, (int)Math.ceil(height * HEIGHT_FRACTION))); }

    static final class Session {
        final HeaderCropStream stream;
        private final long deadline;
        private boolean stopped;
        private String status = "PC接続待ち";
        private int attempts, queued, failures, consecutiveFailures;
        private long latencyTotal, latencyMax;
        private String dimensions = "未計測";

        Session(long now, HeaderCropStream stream) {
            deadline = now + DURATION_MS;
            this.stream = stream;
        }
        synchronized boolean active(long now) { return !stopped && now < deadline; }
        synchronized void stop() { stopped = true; stream.close(); }
        synchronized void waiting(long now, String reason) {
            if (active(now)) status = reason;
        }
        synchronized void attempt(long now) {
            if (active(now)) { attempts++; status = "取得・切り抜き中"; }
        }
        synchronized void failed(long now, String reason, boolean fatal) {
            if (!active(now)) return;
            failures++;
            consecutiveFailures++;
            status = reason;
            if (fatal || consecutiveFailures >= 3) {
                status += "（停止）";
                stop();
            }
        }
        synchronized void result(long now, int display, int width, int height,
                                 int cw, int ch, long latency, boolean sent) {
            if (!active(now)) return;
            consecutiveFailures = 0;
            if (!sent) { status = "PC切断・画像破棄"; return; }
            queued++;
            latencyTotal += Math.max(0, latency);
            latencyMax = Math.max(latencyMax, latency);
            dimensions = "display " + display + " / 元 " + width + "×" + height + " / 転送 " + cw + "×" + ch;
            status = "切り抜き画像を送信キューに追加";
        }
        synchronized String report(long now) {
            String state = active(now) ? "検証中（残り " + ((deadline - now + 999) / 1000) + "秒）" : "停止中";
            return state + "\n" + stream.status() + "\n" + status
                    + "\n撮影試行 " + attempts + " / 送信キュー " + queued + " / 失敗 " + failures
                    + "\n" + dimensions
                    + "\n撮影～切り抜き時間: " + (queued == 0 ? "未計測" :
                    "平均 " + latencyTotal / queued + "ms / 最大 " + latencyMax + "ms")
                    + "\nOCR・ゲーム判定はPC側で実行";
        }
    }
}
