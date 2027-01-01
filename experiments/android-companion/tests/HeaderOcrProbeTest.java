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
        HeaderOcrProbe.Session s = new HeaderOcrProbe.Session(0, new HeaderCropStream(0));
        s.attempt(0);
        s.result(100, 66, 1920, 1080, 404, 157, 100, true);
        eq(true, s.report(100).contains("送信キュー 1"));
        eq(true, s.report(100).contains("平均 100ms"));
        s.result(110, 66, 1920, 1080, 404, 157, 100, false);
        eq(true, s.report(110).contains("PC切断・画像破棄"));
        s.failed(4000, "secure", true);
        eq(false, s.active(4001));
        s.result(5000, 66, 1920, 1080, 404, 157, 10, true);
        eq(true, s.report(5000).contains("送信キュー 1"));
        HeaderOcrProbe.Session retry = new HeaderOcrProbe.Session(0, new HeaderCropStream(0));
        retry.failed(1, "capture fail", false);
        retry.failed(2, "capture fail", false);
        eq(true, retry.active(3));
        retry.failed(3, "capture fail", false);
        eq(false, retry.active(4));
        HeaderOcrProbe.Session timeout = new HeaderOcrProbe.Session(0, new HeaderCropStream(0));
        timeout.attempt(HeaderOcrProbe.DURATION_MS);
        eq(false, timeout.active(HeaderOcrProbe.DURATION_MS));
        eq(true, timeout.report(HeaderOcrProbe.DURATION_MS).contains("撮影試行 0"));
        System.out.println("Header crop session: " + checks + " checks passed");
    }
}
