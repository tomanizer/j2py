import java.util.List;

public class IndexSearch {
    int first(List<String> names, String name) {
        return names.indexOf(name);
    }

    int last(List<String> names, String name) {
        return names.lastIndexOf(name);
    }

    int lastDot(String path) {
        return path.lastIndexOf('.');
    }

    int dotBefore(String path, int end) {
        return path.lastIndexOf('.', end);
    }

    int codePoint(String text, int code) {
        return text.indexOf(code);
    }
}
