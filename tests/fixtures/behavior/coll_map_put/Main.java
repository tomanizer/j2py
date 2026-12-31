import java.util.HashMap;
import java.util.Hashtable;
import java.util.Map;

public class Main {
    static Map<String, String> none() {
        System.out.println("receiver");
        return null;
    }

    static String text(String value) {
        System.out.println(value);
        return value;
    }

    static String show(String value) {
        return value == null ? "null" : value;
    }

    public static void main(String[] args) {
        Map<String, String> names = new HashMap<>();
        System.out.println(show(names.put("key", "alpha")));
        System.out.println(show(names.put("key", null)));
        System.out.println(show(names.put("key", "beta")));
        System.out.println(names.size());
        System.out.println(show(names.put(null, "nothing")));
        System.out.println(show(names.put(null, "something")));
        System.out.println(show(names.get("key")));
        System.out.println(names.put("key", "gamma").length());

        Map<Integer, Integer> squares = new HashMap<>();
        int i = 2;
        squares.put(i++, i * i);
        System.out.println(squares.get(2));

        try {
            none().put(text("first"), text("second"));
        } catch (NullPointerException expected) {
            System.out.println("null receiver");
        }

        Hashtable<String, String> table = new Hashtable<>();
        try {
            table.put(null, "value");
        } catch (NullPointerException expected) {
            System.out.println("null key");
        }
        try {
            table.put("key", null);
        } catch (NullPointerException expected) {
            System.out.println("null value");
        }
        System.out.println(table.size());
    }
}
