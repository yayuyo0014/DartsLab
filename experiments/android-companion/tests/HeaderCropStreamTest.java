package jp.dartslab.probe;

import java.io.DataInputStream;
import java.net.Socket;
import java.net.ServerSocket;
import java.net.InetAddress;
import java.util.Arrays;

public final class HeaderCropStreamTest {
    private static void check(boolean value) {
        if (!value) throw new AssertionError("failed");
    }
    private static HeaderCropStream.Frame frame(long seq) {
        return new HeaderCropStream.Frame(seq, 12345, 67890, 66, 1920, 1080, 404, 157, new byte[] {1,2,3});
    }
    private static void waitFor(java.util.function.BooleanSupplier condition) throws Exception {
        for (int i = 0; i < 350 && !condition.getAsBoolean(); i++) Thread.sleep(20);
        check(condition.getAsBoolean());
    }
    public static void main(String[] args) throws Exception {
        try (HeaderCropStream stream = new HeaderCropStream(0)) {
            check(!stream.publish(frame(1)));
            stream.start();
            waitFor(() -> stream.boundPort() > 0);
            try (Socket socket = new Socket("127.0.0.1", stream.boundPort());
                 DataInputStream in = new DataInputStream(socket.getInputStream())) {
                socket.setSoTimeout(4000);
                check(in.readInt() == HeaderCropStream.MAGIC);
                waitFor(stream::connected);
                check(stream.publish(frame(2)));
                check(in.readLong() == 2 && in.readLong() == 12345 && in.readLong() == 67890);
                check(in.readInt() == 66 && in.readInt() == 1920 && in.readInt() == 1080);
                check(in.readInt() == 404 && in.readInt() == 157 && in.readInt() == 3);
                check(in.readInt() == 0 && in.readInt() == 0 && in.readInt() == 0);
                check(Arrays.equals(in.readNBytes(3), new byte[] {1,2,3}));
                check(Arrays.equals(in.readNBytes(60), new byte[60]));
                check(stream.publish(new HeaderCropStream.Frame(3, 12345, 67890, 66,
                        1920, 1080, 404, 157, new byte[] {1,2,3}, 512, 96, new byte[] {4,5})));
                check(in.readLong() == 3 && in.readLong() == 12345 && in.readLong() == 67890);
                check(in.readInt() == 66 && in.readInt() == 1920 && in.readInt() == 1080);
                check(in.readInt() == 404 && in.readInt() == 157 && in.readInt() == 3);
                check(in.readInt() == 512 && in.readInt() == 96 && in.readInt() == 2);
                check(Arrays.equals(in.readNBytes(3), new byte[] {1,2,3}));
                check(Arrays.equals(in.readNBytes(2), new byte[] {4,5}));
            }
            waitFor(() -> !stream.connected());
            check(!stream.publish(frame(3)));
            // The continuous session waits after disconnection and can resume.
            try (Socket socket = new Socket("127.0.0.1", stream.boundPort());
                 DataInputStream in = new DataInputStream(socket.getInputStream())) {
                socket.setSoTimeout(4000);
                check(in.readInt() == HeaderCropStream.MAGIC);
                waitFor(stream::connected);
                check(stream.publish(frame(4)));
                check(in.readLong() == 4);
            }
        }
        // A bind failure is terminal instead of waiting forever.
        try (ServerSocket occupied = new ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"));
             HeaderCropStream blocked = new HeaderCropStream(occupied.getLocalPort())) {
            blocked.start();
            waitFor(blocked::listenerFailed);
            check(!blocked.connected());
        }
        System.out.println("Crop stream: localhost handshake, metadata, payload, heartbeat, disconnect/reconnect, bind failure, close OK");
    }
}
