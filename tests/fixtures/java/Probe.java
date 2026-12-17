public class Probe {
    public static int bump(int n) { return n + 1; }
    public static int remainder(int n) { return n % 3; }
    public static int half(int n) { return n / 2; }
    public static int length(String s) { return s.length(); }
    public static String label(String s) { return "value=" + s; }
    public static int lookup(int[] values, int i) { return values[i]; }
}
