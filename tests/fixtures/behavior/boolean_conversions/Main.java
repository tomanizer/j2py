public class Main {
    static boolean flag() { return true; }
    public static void main(String[] args) {
        Boolean boxed = false;
        System.out.println(Boolean.valueOf(flag()) ? 1 : 0);
        System.out.println(Boolean.valueOf(1 < 2) ? 1 : 0);
        System.out.println(Boolean.valueOf(!boxed) ? 1 : 0);
        System.out.println(Boolean.valueOf("TrUe") ? 1 : 0);
        System.out.println(Boolean.parseBoolean(null) ? 1 : 0);
    }
}
