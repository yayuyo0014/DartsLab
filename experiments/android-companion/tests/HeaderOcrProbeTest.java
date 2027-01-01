package jp.dartslab.probe;

public final class HeaderOcrProbeTest {
    private static int checks;
    private static void eq(Object expected, Object actual) {
        checks++;
        if (!java.util.Objects.equals(expected, actual)) {
            throw new AssertionError("expected " + expected + ", got " + actual);
        }
    }
    private static void reading(String text, String game, int round, int max) {
        HeaderOcrProbe.Reading r = HeaderOcrProbe.parse(text);
        eq(game, r.game);
        eq(round, r.round);
        eq(max, r.maxRound);
    }
    public static void main(String[] args) {
        // Synthetic text reflecting the two user-supplied screen layouts. No UI imagery in tests.
        reading("501\n1/15 ROUND", "501", 1, 15);
        reading("STANDARD\nCRICKET\n1/15 ROUND", "CRICKET", 1, 15);
        reading("701\n3 / 15 ROUND", "701", 3, 15);
        reading("COUNT-UP\n8/8 ROUND", "COUNT-UP", 8, 8);
        reading("EAGLE'S EYE\n1 / 8 round", "EAGLE'S EYE", 1, 8);
        reading("５０１\n１／１５ ＲＯＵＮＤ", "501", 1, 15);
        reading("501\n16/15 ROUND", "501", 0, 0);
        reading("501", "501", 0, 0);
        reading("301\n501\n1/15 ROUND", null, 1, 15);
        reading("garbage", null, 0, 0);
        reading("some account 501", null, 0, 0);
        reading("1/15 ROUND", null, 1, 15);
        reading(null, null, 0, 0);
        eq(404, HeaderOcrProbe.cropWidth(1920));
        eq(157, HeaderOcrProbe.cropHeight(1080));
        eq(807, HeaderOcrProbe.cropWidth(3840));
        eq(true, HeaderOcrProbe.parse("501\n1/15 ROUND").complete());
        eq(false, HeaderOcrProbe.parse("501").complete());
        eq(false, HeaderOcrProbe.parse("1/15 ROUND").complete());

        HeaderOcrProbe.Session s = new HeaderOcrProbe.Session(0);
        HeaderOcrProbe.Reading a = HeaderOcrProbe.parse("501\n1/15 ROUND");
        HeaderOcrProbe.Reading b = HeaderOcrProbe.parse("STANDARD CRICKET\n1/15 ROUND");
        s.attempt(0);
        s.result(100, a, 66, 1920, 1080, 404, 157, 100);
        eq(true, s.report(100).contains("2回連続確認: なし"));
        s.attempt(1200);
        s.result(1300, a, 66, 1920, 1080, 404, 157, 100);
        eq(true, s.report(1300).contains("2回連続確認: 501 / 1/15 ROUND"));
        eq(true, s.report(1300).contains("平均 100ms"));
        s.waiting(1500, "公式画面待ち");
        eq(true, s.report(1500).contains("2回連続確認: なし"));
        s.result(1800, b, 66, 1920, 1080, 404, 157, 200);
        s.result(3000, b, 66, 1920, 1080, 404, 157, 200);
        eq(true, s.report(3000).contains("2回連続確認: CRICKET / 1/15 ROUND"));
        eq(true, s.report(3000).contains("平均 150ms / 最大 200ms"));
        s.failed(4000, "secure", true);
        eq(false, s.active(4001));
        s.result(5000, a, 66, 1920, 1080, 404, 157, 10);
        eq(true, s.report(5000).contains("OCR成功 4"));

        HeaderOcrProbe.Session retry = new HeaderOcrProbe.Session(0);
        retry.failed(1, "capture fail", false);
        retry.failed(2, "capture fail", false);
        eq(true, retry.active(3));
        retry.failed(3, "capture fail", false);
        eq(false, retry.active(4));
        HeaderOcrProbe.Session timeout = new HeaderOcrProbe.Session(0);
        timeout.attempt(HeaderOcrProbe.DURATION_MS);
        eq(false, timeout.active(HeaderOcrProbe.DURATION_MS));
        eq(true, timeout.report(HeaderOcrProbe.DURATION_MS).contains("撮影試行 0"));
        System.out.println("HeaderOcrProbe: " + checks + " checks passed");
    }
}
