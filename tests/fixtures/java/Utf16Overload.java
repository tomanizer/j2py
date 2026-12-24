public final class Utf16Overload {
    public static char first(char ch) {
        return ch;
    }

    public static char first(String text) {
        return text == null || text.isEmpty() ? '\0' : text.charAt(0);
    }
}
