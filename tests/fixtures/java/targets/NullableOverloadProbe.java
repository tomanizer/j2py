public final class NullableOverloadProbe {
    public static char first(Character ch) {
        if (ch == null) throw new NullPointerException("ch");
        return ch.charValue();
    }

    public static char first(String text) {
        if (text == null) throw new NullPointerException("text");
        return text.isEmpty() ? '-' : text.charAt(0);
    }

    public static boolean rejectsCharacter(Character ch) {
        try {
            first(ch);
            return false;
        } catch (NullPointerException e) {
            return true;
        }
    }

    public static boolean rejectsString(String text) {
        try {
            first(text);
            return false;
        } catch (NullPointerException e) {
            return true;
        }
    }
}
