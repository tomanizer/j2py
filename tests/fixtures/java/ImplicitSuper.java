public class ImplicitSuper {
    static class Base {
        int size = 5;

        Base() {
        }

        Base(int size) {
            this.size = size;
        }
    }

    static class Plain extends Base {
        int count;
        int next = size + 1;
    }

    static class Written extends Base {
        int doubled = size * 2;

        Written(int size) {
            super(size);
            doubled = doubled + 1;
        }
    }
}
