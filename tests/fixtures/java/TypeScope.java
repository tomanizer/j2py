public class TypeScope {
    static class Early extends Shared {
    }

    static class Shared {
        int code() {
            return 1;
        }
    }

    static class Other {
        static class Shared {
            int code() {
                return 2;
            }
        }
    }

    static class FromOther extends Other.Shared {
    }

    static class Inner extends TypeScope {
    }

    int total() {
        class Local extends Shared {
        }
        return new Local().code() + new FromOther().code() + new Other.Shared().code();
    }
}
