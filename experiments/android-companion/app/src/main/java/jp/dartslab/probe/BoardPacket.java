package jp.dartslab.probe;

/** Known 5-byte DARTSLIVE HOME notifications; an unknown packet is not a miss. */
final class BoardPacket {
    final String kind;
    final String segment;

    private BoardPacket(String kind, String segment) {
        this.kind = kind;
        this.segment = segment;
    }

    static BoardPacket decode(byte[] raw) {
        if (raw.length != 5 || ((raw[0] & 255) != 0xa1 && (raw[0] & 255) != 0xa2)
                || (raw[1] & 255) != 3) return new BoardPacket("unknown", "");
        int code = raw[2] & 255;
        if (code >= 1 && code <= 20) return new BoardPacket("hit", "S" + code + "_INNER");
        if (code <= 40 && code >= 21) return new BoardPacket("hit", "S" + (code - 20) + "_OUTER");
        if (code <= 60 && code >= 41) return new BoardPacket("hit", "D" + (code - 40));
        if (code <= 80 && code >= 61) return new BoardPacket("hit", "T" + (code - 60));
        if (code == 0x51) return new BoardPacket("hit", "OUTER_BULL");
        if (code == 0x52) return new BoardPacket("hit", "INNER_BULL");
        if (code == 0x54) return new BoardPacket("change", "");
        return new BoardPacket("unknown", "");
    }

    static String hex(byte[] raw) {
        char[] digits = "0123456789abcdef".toCharArray();
        char[] text = new char[raw.length * 2];
        for (int i = 0; i < raw.length; i++) {
            int value = raw[i] & 255;
            text[2 * i] = digits[value >>> 4];
            text[2 * i + 1] = digits[value & 15];
        }
        return new String(text);
    }
}
