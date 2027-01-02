package jp.dartslab.probe;
public final class BannerProbeTest {
    static void check(boolean value) { if(!value) throw new AssertionError("banner gate"); }
    public static void main(String[] args) {
        for (int w : new int[] {1280,1920,3840}) {
            int h=w*9/16;
            BannerProbe.PixelReader stripe=(x,y) -> {
                double xx=(double)x/w, yy=(double)y/h;
                if (xx>.19 && xx<.81 && yy>.42 && yy<.61) {
                    if (xx>.34 && xx<.66 && yy>.46 && yy<.56 && x%29<14) return 0xff111111;
                    return 0xfffdfdfd;
                }
                return 0xff8cb7dd;
            };
            check(BannerProbe.looksLikeBanner(w,h,stripe));
            check(!BannerProbe.looksLikeBanner(w,h,(x,y)->0xffffffff));
            check(!BannerProbe.looksLikeBanner(w,h,(x,y)->0xffcfcfcf));
            check(!BannerProbe.looksLikeBanner(w,h,(x,y)->{
                return (double)y/h>.42 && (double)y/h<.61 ? 0xffffffff : 0xff7fc0dd;
            }));
            check(BannerProbe.right(w)>BannerProbe.left(w));
            check(BannerProbe.bottom(h)>BannerProbe.top(h));
        }
        System.out.println("Banner gate: 3 sizes, white bar with ink / blank bar / uniform screens OK");
    }
}
