package jp.dartslab.probe;

import java.util.Set;

public final class GameLabelProbeTest {
    private static int checks;
    private static void eq(Object expected, Object actual) {
        checks++;
        if (!java.util.Objects.equals(expected, actual)) {
            throw new AssertionError("expected " + expected + ", got " + actual);
        }
    }

    public static void main(String[] args) {
        eq(true, GameLabelProbe.isTarget("com.dartslive.dlhome"));
        eq(false, GameLabelProbe.isTarget("com.android.systemui"));
        eq(false, GameLabelProbe.isTarget("com.dartslive.dlhome.test"));
        eq(false, GameLabelProbe.isTarget(null));
        for (String score : Set.of("301", "501", "701", "901", "1101", "1501")) {
            eq(score, GameLabelProbe.candidate(score));
            eq("01 " + score, GameLabelProbe.candidate("01 " + score));
        }
        eq("501", GameLabelProbe.candidate("５０１"));
        eq("01 501", GameLabelProbe.candidate("ゼロワン 501"));
        eq("COUNT-UP", GameLabelProbe.candidate("count up"));
        eq("COUNT-UP", GameLabelProbe.candidate("カウントアップ"));
        eq("EAGLE'S EYE", GameLabelProbe.candidate("EAGLE’S EYE"));
        eq("CRICKET", GameLabelProbe.candidate("STANDARD CRICKET"));
        eq("01", GameLabelProbe.candidate("01"));
        eq(null, GameLabelProbe.candidate("account 501"));
        eq(null, GameLabelProbe.candidate("user501"));
        eq(null, GameLabelProbe.candidate("500"));
        eq(null, GameLabelProbe.candidate("a".repeat(100)));
        eq(null, GameLabelProbe.candidate(null));

        GameLabelProbe.Session s = new GameLabelProbe.Session(0);
        eq(true, s.active(0));
        s.scan(10, 2, 0, 0, "", Set.of("301"));
        eq(false, s.report(10).contains("301"));
        s.scan(20, 2, 0, 1, "display 4: ノード 3 / 文字あり 1 / 候補 501", Set.of("501"));
        s.event(21);
        eq(true, s.report(21).contains("ゲーム名候補: 501"));
        s.scan(30, 1, 0, 0, "", Set.of());
        eq(true, s.report(30).contains("最後の公式画面: display 4"));
        eq(true, s.report(30).contains("公式イベント 1"));
        eq(true, s.active(GameLabelProbe.DURATION_MS - 1));
        eq(false, s.active(GameLabelProbe.DURATION_MS));
        s.scan(GameLabelProbe.DURATION_MS, 1, 0, 1, "expired", Set.of("301"));
        s.event(GameLabelProbe.DURATION_MS);
        eq(false, s.report(GameLabelProbe.DURATION_MS).contains("expired"));
        eq(true, s.report(GameLabelProbe.DURATION_MS).contains("公式イベント 1"));

        GameLabelProbe.Session stopped = new GameLabelProbe.Session(100);
        stopped.stop();
        stopped.scan(101, 1, 0, 1, "stopped", Set.of("301"));
        eq(false, stopped.active(101));
        eq(true, stopped.report(101).contains("取得回数 0"));
        eq(false, stopped.report(101).contains("301"));
        System.out.println("GameLabelProbe: " + checks + " checks passed");
    }
}
