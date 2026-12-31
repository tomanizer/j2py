public class Main {
    String tidy(String s) {
        String t = s.trim();
        return t.isEmpty() ? "blank" : t;
    }
    boolean hasText(String text) {
        boolean present = !text.isEmpty();
        return present;
    }
    public static void main(String[] args) {
        Main m = new Main();
        System.out.println(m.tidy("   spaced   "));
        System.out.println(m.tidy("    "));
        System.out.println(m.hasText("x") == true ? "present" : "missing");
        System.out.println(m.hasText("") == false ? "empty" : "invalid");
        System.out.println(new StringBuilder('A').toString().isEmpty() ? "empty" : "full");
        System.out.println(new StringBuilder("A").toString().isEmpty() ? "empty" : "full");
        StringBuilder units = new StringBuilder();
        units.append("\uD83D\uDE00", 1, 2);
        System.out.println(units.toString().isEmpty() ? "empty" : "full");
        try {
            m.hasText(null);
        } catch (NullPointerException expected) {
            System.out.println("null receiver");
        }
    }
}
