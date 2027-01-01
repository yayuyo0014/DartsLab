package jp.dartslab.probe;

public class BoardPacketTest {
    private static void expect(int code, String kind, String segment, int prefix) {
        byte[] value = {(byte) prefix, 3, (byte) code, 0, 0x4c};
        BoardPacket p = BoardPacket.decode(value);
        if (!kind.equals(p.kind) || !segment.equals(p.segment)) {
            throw new AssertionError(code + " " + p.kind + " " + p.segment);
        }
    }
    public static void main(String[] args) {
        for (int n=1;n<=20;n++) {
            expect(n,"hit","S"+n+"_INNER",0xa2);
            expect(n+20,"hit","S"+n+"_OUTER",0xa2);
            expect(n+40,"hit","D"+n,0xa2);
            expect(n+60,"hit","T"+n,0xa2);
        }
        expect(0x51,"hit","OUTER_BULL",0xa2);
        expect(0x52,"hit","INNER_BULL",0xa1);
        expect(0x54,"change","",0xa2);
        expect(0x53,"unknown","",0xa2);
        expect(0x52,"unknown","",0xff);
        if (!BoardPacket.decode(new byte[0]).kind.equals("unknown")) throw new AssertionError("length");
        if (!BoardPacket.hex(new byte[]{(byte)0xa2,3,0x52,0,0x4c}).equals("a20352004c"))
            throw new AssertionError("hex");
        System.out.println("82 segments + change + invalid packets + hex: OK");
    }
}
