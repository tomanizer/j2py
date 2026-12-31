import java.util.ArrayList;
import java.util.List;

public class FinalFields {
    private final int major;
    private final String group;
    private final String info;
    private final List<String> notes;
    private int reads;

    FinalFields(int number, String text) {
        this(number, text, null);
    }

    FinalFields(int number, String text, String owner) {
        major = number;
        group = (owner == null) ? "" : owner;
        info = text;
        notes = new ArrayList<>();
    }

    static FinalFields unknown() {
        return new FinalFields(0, null, null);
    }

    String getGroup() {
        reads = reads + 1;
        return group;
    }

    boolean hasInfo() {
        return info != null;
    }

    int total() {
        return major + notes.size() + reads;
    }
}
