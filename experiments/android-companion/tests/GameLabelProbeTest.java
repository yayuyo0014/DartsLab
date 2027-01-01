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

        eq("com.dartslive.dlhome:id/example_button", GameLabelProbe.resourceId("com.dartslive.dlhome:id/example_button"));
        eq("android:id/content", GameLabelProbe.resourceId("android:id/content"));
        eq(null, GameLabelProbe.resourceId("account=1234"));
        eq(null, GameLabelProbe.resourceId("android:id/a\nsecret"));
        eq(null, GameLabelProbe.resourceId("a".repeat(170)));
        eq(null, GameLabelProbe.resourceId(null));
        eq("android.view.SurfaceView", GameLabelProbe.className("android.view.SurfaceView"));
        eq(null, GameLabelProbe.className("personal name"));
        eq(null, GameLabelProbe.className(null));
        eq("class=android.widget.Button / id=android:id/button1 / click=有 / children=0",
                GameLabelProbe.describeNode("android.widget.Button", "android:id/button1", true, 0));
        eq("class=なし / id=なし / click=無 / children=0",
                GameLabelProbe.describeNode("private value", "private value", false, -1));
        eq(true, GameLabelProbe.EventType.CLICK.inspectSource());
        eq(true, GameLabelProbe.EventType.SELECT.inspectSource());
        eq(true, GameLabelProbe.EventType.WINDOW_STATE.inspectSource());
        eq(false, GameLabelProbe.EventType.CONTENT_CHANGE.inspectSource());

        GameLabelProbe.Session s = new GameLabelProbe.Session(0);
        eq(true, s.active(0));
        s.scan(10, 2, 0, 0, "", Set.of("301"));
        eq(false, s.report(10).contains("301"));
        s.scan(20, 2, 0, 1, "display 4: ノード 3 / 文字あり 1 / 候補 501", Set.of("501"));
        s.event(21, GameLabelProbe.EventType.CLICK);
        eq(true, s.report(21).contains("ゲーム名候補: 501"));
        s.scan(30, 1, 0, 0, "", Set.of());
        eq(true, s.report(30).contains("最後の公式画面: display 4"));
        eq(true, s.report(30).contains("公式イベント 1"));
        eq(true, s.report(30).contains("CLICK 1 / SELECT 0"));
        s.eventSource(31, 21, GameLabelProbe.EventType.CLICK, "android.widget.Button",
                GameLabelProbe.describeNode("android.widget.Button", "android:id/button1", true, 0));
        eq(true, s.report(32).contains("CLICK class=android.widget.Button"));
        eq(true, s.report(32).contains("id=android:id/button1"));
        s.eventSource(32, 21, GameLabelProbe.EventType.CONTENT_CHANGE, "android.widget.Button", "ignore");
        eq(false, s.report(32).contains("ignore"));
        s.skippedSource(33);
        eq(true, s.report(33).contains("省略 1件"));
        eq(true, s.active(GameLabelProbe.DURATION_MS - 1));
        eq(false, s.active(GameLabelProbe.DURATION_MS));
        s.scan(GameLabelProbe.DURATION_MS, 1, 0, 1, "expired", Set.of("301"));
        s.event(GameLabelProbe.DURATION_MS, GameLabelProbe.EventType.SELECT);
        eq(false, s.report(GameLabelProbe.DURATION_MS).contains("expired"));
        eq(true, s.report(GameLabelProbe.DURATION_MS).contains("公式イベント 1"));
        s.eventSource(GameLabelProbe.DURATION_MS, 22, GameLabelProbe.EventType.SELECT, "android.widget.Button", "expired");
        eq(false, s.report(GameLabelProbe.DURATION_MS).contains("expired"));
        GameLabelProbe.Session bounded = new GameLabelProbe.Session(0);
        for (int i = 0; i < 20; i++) {
            bounded.event(i, GameLabelProbe.EventType.SELECT);
            bounded.eventSource(i, i, GameLabelProbe.EventType.SELECT, "android.widget.Button", "event-" + i + "-end");
        }
        eq(false, bounded.report(20).contains("event-0-end"));
        eq(true, bounded.report(20).contains("event-19-end"));
        eq(true, bounded.report(20).contains("SELECT 20"));

        GameLabelProbe.Session stopped = new GameLabelProbe.Session(100);
        stopped.stop();
        stopped.scan(101, 1, 0, 1, "stopped", Set.of("301"));
        eq(false, stopped.active(101));
        eq(true, stopped.report(101).contains("取得回数 0"));
        eq(false, stopped.report(101).contains("301"));
        System.out.println("GameLabelProbe: " + checks + " checks passed");
    }
}
