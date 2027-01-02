package jp.dartslab.probe;

/** No new board connections: wait for the saved board to be connected continuously. */
final class PcLaunchGate {
    static final long TIMEOUT_MS = 120_000, SETTLE_MS = 2_000;
    enum Decision { WAIT, READY, TIMEOUT }
    private final long started;
    private long connectedSince = -1;
    PcLaunchGate(long now) { started = now; }
    Decision update(long now, boolean connected) {
        if (now < started || now - started >= TIMEOUT_MS) return Decision.TIMEOUT;
        if (!connected) { connectedSince = -1; return Decision.WAIT; }
        if (connectedSince < 0 || now < connectedSince) connectedSince = now;
        return now - connectedSince >= SETTLE_MS ? Decision.READY : Decision.WAIT;
    }
}
