package jp.dartslab.probe;

public final class PcLaunchGateTest {
    private static int count;
    private static void expect(String action, boolean approved, boolean permission, boolean connected,
                               PcLaunchGate.Decision expected) {
        count++;
        if (PcLaunchGate.decide(action, approved, permission, connected) != expected)
            throw new AssertionError(action + ": " + expected);
    }
    public static void main(String[] args) {
        for (String action : new String[]{PcLaunchGate.PREPARE, PcLaunchGate.LEGACY_START,
                PcLaunchGate.STOP, null, "unknown"}) {
            for (boolean connected : new boolean[]{false, true}) {
                expect(action, true, true, connected, PcLaunchGate.Decision.WAIT_FOR_USER);
            }
        }
        expect(PcLaunchGate.RECEIVE, false, true, true, PcLaunchGate.Decision.NEED_APPROVAL);
        expect(PcLaunchGate.RECEIVE, true, false, true, PcLaunchGate.Decision.NEED_PERMISSION);
        expect(PcLaunchGate.RECEIVE, true, true, false, PcLaunchGate.Decision.NOT_CONNECTED);
        expect(PcLaunchGate.RECEIVE, true, true, true, PcLaunchGate.Decision.READY);
        System.out.println("PcLaunchGateTest: " + count + " checks passed");
    }
}
