package jp.dartslab.probe;

/** The launch action can never arm or initiate a board connection. */
final class PcLaunchGate {
    static final String PREPARE = "jp.dartslab.probe.PC_PREPARE";
    static final String LEGACY_START = "jp.dartslab.probe.PC_START";
    static final String RECEIVE = "jp.dartslab.probe.PC_RECEIVE";
    static final String STOP = "jp.dartslab.probe.PC_STOP";

    enum Decision { WAIT_FOR_USER, NEED_APPROVAL, NEED_PERMISSION, NOT_CONNECTED, READY }

    static Decision decide(String action, boolean approved, boolean permission, boolean connected) {
        if (!RECEIVE.equals(action)) return Decision.WAIT_FOR_USER;
        if (!approved) return Decision.NEED_APPROVAL;
        if (!permission) return Decision.NEED_PERMISSION;
        return connected ? Decision.READY : Decision.NOT_CONNECTED;
    }
}
