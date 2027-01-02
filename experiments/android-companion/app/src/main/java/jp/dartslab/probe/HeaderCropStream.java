package jp.dartslab.probe;

import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;

/** Separate localhost-only, latest-frame channel. Slow OCR cannot block BLE or capture. */
final class HeaderCropStream implements AutoCloseable {
    static final int PORT = 8766, MAGIC = 0x444C4332, MAX_PNG = 1_000_000;
    static final class Frame {
        final long sequence, epochMs, elapsedNs;
        final int displayId, width, height, cropWidth, cropHeight, bannerWidth, bannerHeight;
        final byte[] png, bannerPng;
        Frame(long sequence, long epochMs, long elapsedNs, int displayId,
              int width, int height, int cropWidth, int cropHeight, byte[] png) {
            this(sequence, epochMs, elapsedNs, displayId, width, height, cropWidth, cropHeight,
                    png, 0, 0, null);
        }
        Frame(long sequence, long epochMs, long elapsedNs, int displayId,
              int width, int height, int cropWidth, int cropHeight, byte[] png,
              int bannerWidth, int bannerHeight, byte[] bannerPng) {
            if (sequence <= 0 || png == null || png.length == 0 || png.length > MAX_PNG) {
                throw new IllegalArgumentException("invalid header frame");
            }
            if (bannerPng == null ? (bannerWidth != 0 || bannerHeight != 0)
                    : (bannerPng.length == 0 || bannerPng.length > MAX_PNG
                    || bannerWidth <= 0 || bannerWidth > 512 || bannerHeight <= 0 || bannerHeight > 512)) {
                throw new IllegalArgumentException("invalid banner frame");
            }
            this.sequence = sequence;
            this.epochMs = epochMs;
            this.elapsedNs = elapsedNs;
            this.displayId = displayId;
            this.width = width;
            this.height = height;
            this.cropWidth = cropWidth;
            this.cropHeight = cropHeight;
            this.png = png;
            this.bannerWidth = bannerWidth;
            this.bannerHeight = bannerHeight;
            this.bannerPng = bannerPng;
        }
    }

    private final int port;
    private volatile boolean closed, connected, listenerFailed;
    private volatile ServerSocket listener;
    private volatile Socket client;
    private volatile int boundPort = -1;
    private volatile String status = "PC接続待ち";
    private Frame latest;

    HeaderCropStream(int port) { this.port = port; }
    int boundPort() { return boundPort; }
    boolean connected() { return connected && !closed; }
    String status() { return status; }
    boolean listenerFailed() { return listenerFailed; }

    void start() {
        Thread t = new Thread(this::run, "DartsLabHeaderCropStream");
        t.setDaemon(true);
        t.start();
    }

    synchronized boolean publish(Frame frame) {
        if (!connected()) return false;
        latest = frame; // replace an unsent frame; never hold an unbounded image queue
        notifyAll();
        return true;
    }

    private void run() {
        try (ServerSocket socket = new ServerSocket()) {
            listener = socket;
            if (closed) return;
            socket.setReuseAddress(true);
            socket.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 1);
            boundPort = socket.getLocalPort();
            while (!closed) {
                try (Socket connection = socket.accept()) {
                    client = connection;
                    if (closed) return;
                    connection.setTcpNoDelay(true);
                    connection.setSendBufferSize(65536);
                    serve(connection);
                } catch (IOException e) {
                    if (!closed) status = "PC再接続待ち";
                } finally {
                    synchronized (this) { connected = false; latest = null; }
                    client = null;
                }
            }
        } catch (IOException e) {
            if (!closed) {
                status = "画像転送待受失敗";
                listenerFailed = true;
            }
        } finally { listener = null; }
    }

    private void serve(Socket socket) throws IOException {
        DataOutputStream out = new DataOutputStream(new BufferedOutputStream(socket.getOutputStream()));
        out.writeInt(MAGIC);
        out.flush();
        synchronized (this) {
            if (closed) return;
            latest = null;
            connected = true;
            status = "PC画像転送中";
        }
        while (!closed) {
            Frame frame;
            synchronized (this) {
                if (latest == null && !closed) {
                    try { wait(2000); }
                    catch (InterruptedException e) { Thread.currentThread().interrupt(); return; }
                }
                frame = latest;
                latest = null;
            }
            if (closed) return;
            if (frame == null) {
                // DLC2: fixed 60-byte header, all zero is a heartbeat.
                out.write(new byte[60]);
            } else {
                out.writeLong(frame.sequence);
                out.writeLong(frame.epochMs);
                out.writeLong(frame.elapsedNs);
                out.writeInt(frame.displayId);
                out.writeInt(frame.width);
                out.writeInt(frame.height);
                out.writeInt(frame.cropWidth);
                out.writeInt(frame.cropHeight);
                out.writeInt(frame.png.length);
                out.writeInt(frame.bannerWidth);
                out.writeInt(frame.bannerHeight);
                out.writeInt(frame.bannerPng == null ? 0 : frame.bannerPng.length);
                out.write(frame.png);
                if (frame.bannerPng != null) out.write(frame.bannerPng);
            }
            out.flush();
        }
    }

    @Override public void close() {
        synchronized (this) {
            if (closed) return;
            closed = true;
            connected = false;
            latest = null;
            status = "停止中";
            notifyAll();
        }
        Socket active = client;
        if (active != null) try { active.close(); } catch (IOException ignored) {}
        ServerSocket server = listener;
        if (server != null) try { server.close(); } catch (IOException ignored) {}
    }
}
