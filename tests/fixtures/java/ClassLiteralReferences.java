import java.util.List;
import java.util.stream.Collectors;

public class ClassLiteralReferences {
    static class Animal {}

    static class Dog extends Animal {}

    interface Named {}

    interface Rule {
        boolean test(Object value);
    }

    interface ClassRule {
        boolean test(Class<?> value);
    }

    static final Rule DOGS = Dog.class::isInstance;

    static final Rule IS_STRING = String.class::isInstance;

    public static Rule animalRule() {
        return Animal.class::isInstance;
    }

    public static ClassRule assignableRule() {
        return Animal.class::isAssignableFrom;
    }

    public static Rule ownerRule() {
        return ClassLiteralReferences.class::isInstance;
    }

    public static List<Object> animals(List<Object> values) {
        return values.stream().filter(Animal.class::isInstance).collect(Collectors.toList());
    }

    public static ClassRule stringRule() {
        return String.class::isAssignableFrom;
    }

    public static Rule qualifiedStringRule() {
        return java.lang.String.class::isInstance;
    }

    public static Rule namedRule() {
        return Named.class::isInstance;
    }

    public static List<Object> strings(List<Object> values) {
        return values.stream().filter(String.class::isInstance).collect(Collectors.toList());
    }
}
