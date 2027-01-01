package jp.dartslab.probe;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

public class LiveStreamTest {
    private static void contains(String text, String expected) {
        if (text == null || !text.contains(expected)) throw new AssertionError(text + " missing " + expected);
    }

    public static void main(String[] args) throws Exception {
        try (LiveStream stream = new LiveStream(0, 2, ignored -> {})) {
            stream.start();
            for (int i = 0; i < 100 && stream.boundPort() < 0; i++) Thread.sleep(20);
            if (stream.boundPort() < 0) throw new AssertionError("server did not bind");
            BoardPacket p = BoardPacket.decode(new byte[] {(byte)0xa2,3,0x52,0,0x4c});
            for (int i=1;i<=3;i++) stream.publish(i,1000+i,2000+i,p,"a20352004c");
            try (Socket socket = new Socket("127.0.0.1",stream.boundPort())) {
                socket.setSoTimeout(4000);
                BufferedReader in = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
                contains(in.readLine(),"\"type\":\"hello\"");
                contains(in.readLine(),"\"sequence\":2");
                contains(in.readLine(),"\"sequence\":3");
                stream.publish(4,1004,2004,p,"a20352004c");
                contains(in.readLine(),"\"sequence\":4");
                contains(in.readLine(),"\"type\":\"heartbeat\"");
            }
            try (Socket socket = new Socket("127.0.0.1", stream.boundPort())) {
                socket.setSoTimeout(8000);
                BufferedReader in = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
                contains(in.readLine(),"\"type\":\"hello\"");
                contains(in.readLine(),"\"sequence\":3");
                contains(in.readLine(),"\"sequence\":4");
            }
        }
        System.out.println("Live TCP: buffered/realtime/heartbeat/reconnect OK");
    }
}
