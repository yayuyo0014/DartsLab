package jp.dartslab.probe;

public final class HeaderOcrProbeTest {
    private static int checks;
    private static void eq(Object expected, Object actual) {
        checks++;
        if (!java.util.Objects.equals(expected, actual)) {
            throw new AssertionError("expected " + expected + ", got " + actual);
        }
    }
    public static void main(String[] args) {
        eq(404, HeaderOcrProbe.cropWidth(1920));
        eq(157, HeaderOcrProbe.cropHeight(1080));
        eq(807, HeaderOcrProbe.cropWidth(3840));
        eq(800, HeaderOcrProbe.DEFAULT_POLL_MS);
        eq("0.8秒", HeaderOcrProbe.intervalLabel(800));
        eq("1.2秒", HeaderOcrProbe.intervalLabel(1200));
        eq("2.0秒", HeaderOcrProbe.intervalLabel(2000));
        for (int ms : new int[] {500, 800, 1200, 2000}) {
            eq(ms, HeaderOcrProbe.normalizePollMs(ms));
            HeaderOcrProbe.Session option = new HeaderOcrProbe.Session(0, ms, new HeaderCropStream(0));
            eq(ms, option.pollMs);
            eq(true, option.report(0).contains(HeaderOcrProbe.intervalLabel(ms)));
            option.stop();
        }
        for (int bad : new int[] {-1, 0, 100, 1500, 4000}) {
            eq(800, HeaderOcrProbe.normalizePollMs(bad));
        }
        int[] options = HeaderOcrProbe.pollOptions();
        options[0] = 10;
        eq(500, HeaderOcrProbe.pollOptions()[0]);

        HeaderOcrProbe.Session s = new HeaderOcrProbe.Session(0, 800, new HeaderCropStream(0));
        s.attempt();
        s.result(66, 1920, 1080, 404, 157, 100, true);
        eq(true, s.report(100).contains("送信キュー 1"));
        eq(true, s.report(100).contains("平均 100ms"));
        s.result(66, 1920, 1080, 404, 157, 100, false);
        eq(true, s.report(110).contains("PC切断・画像破棄"));
        s.failed("secure", true);
        eq(false, s.active());
        s.result(66, 1920, 1080, 404, 157, 10, true);
        eq(true, s.report(5000).contains("送信キュー 1"));
        HeaderOcrProbe.Session retry = new HeaderOcrProbe.Session(0, 500, new HeaderCropStream(0));
        retry.failed("capture fail", false);
        retry.failed("capture fail", false);
        eq(true, retry.active());
        retry.result(66, 1920, 1080, 404, 157, 50, true);
        retry.failed("capture fail", false);
        retry.failed("capture fail", false);
        eq(true, retry.active());
        retry.failed("capture fail", false);
        eq(false, retry.active());

        // Former three-minute deadline and a simulated hour must not stop transfer.
        HeaderOcrProbe.Session continuous = new HeaderOcrProbe.Session(0, 1200, new HeaderCropStream(0));
        continuous.waiting("PC解析アプリの画像受信待ち（撮影なし）");
        eq(true, continuous.report(180_000).contains("3分 0秒 / 時間制限なし"));
        eq(true, continuous.report(3_600_000).contains("60分 0秒 / 時間制限なし"));
        eq(true, continuous.report(3_600_000).contains("撮影試行 0"));
        eq(true, continuous.active());
        continuous.attempt();
        continuous.result(66, 1920, 1080, 404, 157, 50, true);
        eq(true, continuous.report(3_600_050).contains("撮影試行 1 / 送信キュー 1"));
        continuous.stop();
        eq(false, continuous.active());
        continuous.attempt();
        continuous.result(66, 1920, 1080, 404, 157, 50, true);
        eq(true, continuous.report(3_700_000).contains("撮影試行 1 / 送信キュー 1"));
        eq(false, continuous.stream.connected());
        System.out.println("Header crop session: " + checks + " checks passed");
    }
}
