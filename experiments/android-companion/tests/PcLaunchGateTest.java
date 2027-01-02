package jp.dartslab.probe;

public final class PcLaunchGateTest {
    private static void expect(PcLaunchGate gate, long at, boolean connected, PcLaunchGate.Decision expected) {
        if (gate.update(at, connected) != expected) throw new AssertionError("at " + at + ": " + expected);
    }
    public static void main(String[] args) {
        PcLaunchGate gate = new PcLaunchGate(100);
        expect(gate, 100, false, PcLaunchGate.Decision.WAIT);
        expect(gate, 500, true, PcLaunchGate.Decision.WAIT);
        expect(gate, 2499, true, PcLaunchGate.Decision.WAIT);
        expect(gate, 2500, true, PcLaunchGate.Decision.READY);
        gate = new PcLaunchGate(100);
        expect(gate, 500, true, PcLaunchGate.Decision.WAIT);
        expect(gate, 1500, false, PcLaunchGate.Decision.WAIT);
        expect(gate, 2000, true, PcLaunchGate.Decision.WAIT);
        expect(gate, 3999, true, PcLaunchGate.Decision.WAIT);
        expect(gate, 4000, true, PcLaunchGate.Decision.READY);
        gate = new PcLaunchGate(100);
        expect(gate, 120099, true, PcLaunchGate.Decision.WAIT);
        expect(gate, 120100, true, PcLaunchGate.Decision.TIMEOUT);
        expect(gate, 99, false, PcLaunchGate.Decision.TIMEOUT);
        System.out.println("PcLaunchGateTest: 12 checks passed");
    }
}
