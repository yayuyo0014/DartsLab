package jp.dartslab.probe;

import java.io.BufferedWriter;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.function.Consumer;

/** Localhost-only, one-way stream. Never blocks BLE reception on socket I/O. */
final class LiveStream implements AutoCloseable {
    private static final class Frame {
        final long sequence;
        final String json;
        Frame(long sequence, String json) { this.sequence = sequence; this.json = json; }
    }
    private final String session = UUID.randomUUID().toString();
    private final int port;
    private final Consumer<String> status;
    private final ArrayDeque<Frame> ring = new ArrayDeque<>();
    private final int limit;
    private volatile boolean closed;
    private volatile ServerSocket listener;
    private volatile Socket client;
    private volatile int boundPort = -1;

    LiveStream(int port, int limit, Consumer<String> status) {
        if (limit < 1) throw new IllegalArgumentException("limit");
        this.port = port;
        this.limit = limit;
        this.status = status;
    }

    String session() { return session; }
    int boundPort() { return boundPort; }

    void start() {
        Thread thread = new Thread(this::run, "PixelProbeLive");
        thread.setDaemon(true);
        thread.start();
    }

    void publish(long seq, long epoch, long tick, BoardPacket packet, String raw) {
        // Only fixed values, a generated UUID, numbers and hex are interpolated.
        String json = "{\"type\":\"notification\",\"session\":\"" + session
                + "\",\"sequence\":" + seq + ",\"utc_epoch_ms\":" + epoch
                + ",\"elapsed_realtime_ns\":" + tick + ",\"kind\":\"" + packet.kind
                + "\",\"segment\":\"" + packet.segment + "\",\"raw_hex\":\"" + raw + "\"}";
        synchronized (this) {
            if (closed) return;
            ring.addLast(new Frame(seq, json));
            while (ring.size() > limit) ring.removeFirst();
            notifyAll();
        }
    }

    private void report(String value) {
        if (!closed) status.accept(value);
    }

    private void run() {
        try (ServerSocket socket = new ServerSocket()) {
            listener = socket;
            if (closed) return;
            socket.setReuseAddress(true);
            socket.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 1);
            boundPort = socket.getLocalPort();
            report("PC接続待ち（USB）");
            while (!closed) {
                try (Socket connection = socket.accept()) {
                    client = connection;
                    if (closed) return;
                    connection.setTcpNoDelay(true);
                    report("PCへリアルタイム転送中");
                    serve(connection);
                } catch (IOException e) {
                    if (!closed) report("PC切断・再接続待ち");
                } finally {
                    client = null;
                }
            }
        } catch (IOException e) {
            report("PC転送待受失敗（スマホ内保存は継続）: " + e.getMessage());
        } finally {
            listener = null;
        }
    }

    private void serve(Socket connection) throws IOException {
        BufferedWriter writer = new BufferedWriter(new OutputStreamWriter(
                connection.getOutputStream(), StandardCharsets.UTF_8));
        writer.write("{\"type\":\"hello\",\"version\":1,\"session\":\"" + session + "\"}\n");
        writer.flush();
        long cursor = 0;
        while (!closed) {
            List<Frame> send = new ArrayList<>();
            synchronized (this) {
                boolean ready = !ring.isEmpty() && ring.getLast().sequence > cursor;
                if (!ready && !closed) {
                    try { wait(2000); }
                    catch (InterruptedException e) { Thread.currentThread().interrupt(); return; }
                }
                for (Frame frame : ring) if (frame.sequence > cursor) send.add(frame);
            }
            if (closed) return;
            if (send.isEmpty()) {
                writer.write("{\"type\":\"heartbeat\",\"session\":\"" + session + "\"}\n");
            } else {
                for (Frame frame : send) {
                    writer.write(frame.json);
                    writer.newLine();
                    cursor = frame.sequence;
                }
            }
            writer.flush();
        }
    }

    @Override public void close() {
        synchronized (this) {
            if (closed) return;
            closed = true;
            notifyAll();
        }
        Socket active = client;
        if (active != null) try { active.close(); } catch (IOException ignored) {}
        ServerSocket server = listener;
        if (server != null) try { server.close(); } catch (IOException ignored) {}
    }
}
