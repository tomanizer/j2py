public class BooleanConversions {
    public boolean primitive(boolean value) { return Boolean.valueOf(value); }
    public boolean text(String value) { return Boolean.valueOf(value); }
    public boolean parse(String value) { return Boolean.parseBoolean(value); }
}
