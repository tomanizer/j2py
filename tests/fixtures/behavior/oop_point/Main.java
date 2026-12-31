import java.util.Objects;

public class Main {
    private final int x;
    private final int y;
    Main(int x, int y) { this.x = x; this.y = y; }
    int manhattan(Main other) { return Math.abs(this.x - other.x) + Math.abs(this.y - other.y); }
    String show() { return "(" + this.x + "," + this.y + ")"; }
    boolean sameType(Object other) {
        return other != null && other.getClass() == getClass();
    }
    static int hashOf(String label) { return Objects.hashCode(label); }
    static int direct(String label) { return label.hashCode() + 2147483647; }
    static int intHash(int n) { return Objects.hashCode(n - 1); }
    static int longHash(boolean first) { return Objects.hashCode(first ? -1 : 0L); }
    static int nullChars(boolean first) { return String.valueOf(first ? null : null).hashCode(); }
    public static void main(String[] args) {
        Main a = new Main(1, 2);
        Main b = new Main(4, 6);
        System.out.println(a.show());
        System.out.println(a.manhattan(b));
        System.out.println(a.sameType(b) ? "same" : "different");
        System.out.println(a.sameType("point") ? "same" : "different");
        System.out.println(a.sameType(null) ? "same" : "different");
        System.out.println(intHash(0));
        System.out.println(longHash(true));
        try {
            System.out.println(nullChars(true));
        } catch (NullPointerException missing) {
            System.out.println("null conditional");
        }
        System.out.println(hashOf(null));
        System.out.println(hashOf("abcdef"));
        System.out.println(hashOf("\uD83D\uDE00"));
        System.out.println(hashOf("\uDE00"));
        System.out.println(hashOf("\uD83D"));
        System.out.println(direct("a"));
        System.out.println(String.valueOf(true).hashCode());
        System.out.println(Objects.hashCode(String.valueOf(false)));
        System.out.println(String.valueOf((Object) null).hashCode());
        try {
            System.out.println(String.valueOf(null).hashCode());
        } catch (NullPointerException missing) {
            System.out.println("null char array");
        }
        try {
            direct(null);
        } catch (NullPointerException missing) {
            System.out.println("null receiver");
        }
    }
}
