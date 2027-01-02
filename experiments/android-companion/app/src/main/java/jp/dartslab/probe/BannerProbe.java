package jp.dartslab.probe;

/** Sample only the expected white transition banner on an existing official screenshot. */
final class BannerProbe {
    static final int MAX_WIDTH = 512;
    @FunctionalInterface interface PixelReader { int at(int x, int y); }

    static int left(int width) { return (int)Math.round(width * .245); }
    static int right(int width) { return (int)Math.round(width * .755); }
    static int top(int height) { return (int)Math.round(height * .43); }
    static int bottom(int height) { return (int)Math.round(height * .60); }

    private static int pixel(int w, int h, PixelReader pixels, double x, double y) {
        return pixels.at((int)Math.round(x*(w-1)), (int)Math.round(y*(h-1)));
    }
    private static boolean white(int rgb) {
        return ((rgb>>16)&255) >= 235 && ((rgb>>8)&255) >= 235 && (rgb&255) >= 235;
    }
    private static boolean dark(int rgb) {
        return ((rgb>>16)&255) <= 100 && ((rgb>>8)&255) <= 100 && (rgb&255) <= 100;
    }
    static boolean looksLikeBanner(int w, int h, PixelReader pixels) {
        if (w <= h || h < 120) return false;
        int margins = 0;
        for (double x : new double[] {.21,.30,.4,.5,.6,.7,.78})
            for (double y : new double[] {.435,.445,.58,.59})
                if (white(pixel(w,h,pixels,x,y))) margins++;
        if (margins < 26) return false; // uniform white inside the top/bottom margins
        int outside = 0;
        for (double x : new double[] {.23,.32,.42,.5,.58,.68,.77})
            for (double y : new double[] {.39,.635})
                if (white(pixel(w,h,pixels,x,y))) outside++;
        if (outside > 7) return false; // reject solid white screens
        int ink = 0;
        for (int i=0; i<23; i++)
            for (int j=0; j<8; j++)
                if (dark(pixel(w,h,pixels,.28+.44*i/22,.465+.09*j/7))) ink++;
        return ink >= 8; // some dark lettering, but no text recognition on the phone
    }
}
