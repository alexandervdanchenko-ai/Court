package ru.danchenko.courtmonitor.review;

import java.io.ByteArrayInputStream;
import java.nio.ByteBuffer;
import java.nio.channels.SeekableByteChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.SecureDirectoryStream;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributeView;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import org.gradle.api.DefaultTask;
import org.gradle.api.GradleException;
import org.gradle.api.Project;
import org.gradle.api.file.RegularFile;
import org.gradle.api.file.RegularFileProperty;
import org.gradle.api.tasks.InputFile;
import org.gradle.api.tasks.PathSensitive;
import org.gradle.api.tasks.PathSensitivity;
import org.gradle.api.tasks.TaskAction;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.xml.sax.SAXException;
import org.xml.sax.SAXParseException;
import org.xml.sax.helpers.DefaultHandler;

public abstract class MergedManifestVerifierTask extends DefaultTask {
    private static final int LIMIT = 262144;
    private static final String NS = "http://schemas.android.com/apk/res/android";
    private Path scope;
    private Path selected;
    private BasicFileAttributes initial;
    private boolean consumed;

    @InputFile
    @PathSensitive(PathSensitivity.NONE)
    public abstract RegularFileProperty getMergedManifest();

    private static void require(boolean value) {
        if (!value) throw new GradleException("HOLD_MANIFEST_VERIFY_CONTRACT");
    }

    private static Path canonical(Path path) throws Exception {
        require(path.isAbsolute() && path.equals(path.normalize())
                && path.toFile().getCanonicalFile().equals(path.toFile().getAbsoluteFile()));
        return path;
    }

    static Path checkedScope(Project project) {
        try {
            String value = System.getenv("COURTMONITOR_MANIFEST_VERIFY_SCOPE");
            require(value != null && !value.isBlank() && value.length() <= 4096);
            Path scope = canonical(Path.of(value));
            require("overlay".equals(scope.getFileName().toString())
                    && scope.getParent().getFileName().toString().matches("courtmonitor-accessor-commission-[0-9]{1,20}-[0-9]{1,8}")
                    && Files.isDirectory(scope, LinkOption.NOFOLLOW_LINKS) && !Files.isSymbolicLink(scope)
                    && canonical(project.getRootProject().getRootDir().toPath()).equals(scope.resolve("source/android"))
                    && canonical(project.getProjectDir().toPath()).equals(scope.resolve("source/android/app")));
            return scope;
        } catch (Exception ignored) {
            throw new GradleException("HOLD_MANIFEST_VERIFY_SCOPE");
        }
    }

    private static boolean singleLink(Path file) throws Exception {
        Object count = Files.getAttribute(file, "unix:nlink", LinkOption.NOFOLLOW_LINKS);
        return count instanceof Number && ((Number) count).longValue() == 1;
    }

    static Path checkedLocation(Path scope, RegularFile location) {
        try {
            Path build = scope.resolve("source/android/app/build");
            Path file = canonical(location.getAsFile().toPath());
            require(file.startsWith(build) && !file.equals(build)
                    && "AndroidManifest.xml".equals(file.getFileName().toString()));
            Path relative = scope.relativize(file);
            require(relative.getNameCount() <= 20);
            Path current = scope;
            for (Path name : relative) {
                current = current.resolve(name);
                require(!Files.isSymbolicLink(current));
            }
            if (Files.exists(file, LinkOption.NOFOLLOW_LINKS)) {
                BasicFileAttributes attrs = Files.readAttributes(file, BasicFileAttributes.class,
                        LinkOption.NOFOLLOW_LINKS);
                require(attrs.isRegularFile() && attrs.fileKey() != null
                        && attrs.size() > 0 && attrs.size() <= LIMIT && singleLink(file));
            }
            return file;
        } catch (Exception ignored) {
            throw new GradleException("HOLD_MANIFEST_VERIFY_LOCATION");
        }
    }

    // Only after approved producers complete, before delegate task execution.
    final void prepare(Path approvedScope) {
        try {
            require(scope == null && selected == null && initial == null && !consumed);
            getMergedManifest().finalizeValue();
            Path file = checkedLocation(approvedScope, getMergedManifest().get());
            BasicFileAttributes attrs = Files.readAttributes(file, BasicFileAttributes.class,
                    LinkOption.NOFOLLOW_LINKS);
            require(attrs.isRegularFile() && attrs.fileKey() != null
                    && attrs.size() > 0 && attrs.size() <= LIMIT && singleLink(file));
            scope = approvedScope;
            selected = file;
            initial = attrs;
        } catch (Exception ignored) {
            throw new GradleException("HOLD_MANIFEST_VERIFY_PREPARE");
        }
    }

    private static boolean same(BasicFileAttributes a, BasicFileAttributes b) {
        return a.isRegularFile() && b.isRegularFile() && a.fileKey() != null
                && Objects.equals(a.fileKey(), b.fileKey()) && a.size() == b.size()
                && a.lastModifiedTime().equals(b.lastModifiedTime()) && a.creationTime().equals(b.creationTime());
    }

    private static byte[] readAt(SecureDirectoryStream<Path> dir, Path relative,
            int index, BasicFileAttributes expected) throws Exception {
        Path name = relative.getName(index);
        if (index + 1 < relative.getNameCount()) {
            try (SecureDirectoryStream<Path> child = dir.newDirectoryStream(name, LinkOption.NOFOLLOW_LINKS)) {
                return readAt(child, relative, index + 1, expected);
            }
        }
        BasicFileAttributeView view = dir.getFileAttributeView(name, BasicFileAttributeView.class,
                LinkOption.NOFOLLOW_LINKS);
        require(view != null && same(expected, view.readAttributes()));
        ByteBuffer data = ByteBuffer.allocate(LIMIT + 1);
        try (SeekableByteChannel channel = dir.newByteChannel(name,
                Set.of(StandardOpenOption.READ, LinkOption.NOFOLLOW_LINKS))) {
            require(channel.size() == expected.size());
            while (data.hasRemaining()) {
                int count = channel.read(data);
                if (count < 0) break;
                require(count > 0);
            }
            require(channel.size() == expected.size());
        }
        require(data.position() == expected.size() && data.position() <= LIMIT && same(expected, view.readAttributes()));
        return Arrays.copyOf(data.array(), data.position());
    }

    private static byte[] readBounded(Path scope, Path file, BasicFileAttributes expected) throws Exception {
        require(canonical(scope).equals(scope) && canonical(file).equals(file) && singleLink(file)
                && same(expected, Files.readAttributes(file, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS)));
        try (DirectoryStream<Path> stream = Files.newDirectoryStream(scope.getParent())) {
            require(stream instanceof SecureDirectoryStream<?>);
            @SuppressWarnings("unchecked")
            SecureDirectoryStream<Path> parent = (SecureDirectoryStream<Path>) stream;
            try (SecureDirectoryStream<Path> safe = parent.newDirectoryStream(scope.getFileName(), LinkOption.NOFOLLOW_LINKS)) {
                byte[] data = readAt(safe, scope.relativize(file), 0, expected);
                require(same(expected, Files.readAttributes(file, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS))
                        && canonical(file).equals(file) && singleLink(file));
                return data;
            }
        }
    }

    private static boolean unqualified(Node node, String name) {
        return node.getNodeType() == Node.ELEMENT_NODE && name.equals(node.getNodeName())
                && (node.getNamespaceURI() == null || node.getNamespaceURI().isEmpty());
    }

    private static void attributes(Element element, Map<String, String> expected) {
        var attrs = element.getAttributes();
        require(attrs.getLength() == expected.size());
        for (int i = 0; i < attrs.getLength(); i++) {
            Node attr = attrs.item(i);
            require(NS.equals(attr.getNamespaceURI()) && expected.containsKey(attr.getLocalName())
                    && expected.get(attr.getLocalName()).equals(attr.getNodeValue()));
        }
    }

    private static Element soleChild(Element parent, boolean expectChild) {
        Element found = null;
        var children = parent.getChildNodes();
        require(children.getLength() <= 64);
        for (int i = 0; i < children.getLength(); i++) {
            Node child = children.item(i);
            if (child.getNodeType() == Node.ELEMENT_NODE) {
                require(found == null && expectChild);
                found = (Element) child;
            } else if (child.getNodeType() == Node.TEXT_NODE) {
                require(child.getNodeValue().matches("[ \\t\\r\\n]*"));
            } else {
                require(child.getNodeType() == Node.COMMENT_NODE);
            }
        }
        require((found != null) == expectChild);
        return found;
    }

    private static void verifyShape(byte[] bytes) throws Exception {
        var f = DocumentBuilderFactory.newDefaultInstance();
        f.setNamespaceAware(true);
        f.setValidating(false);
        f.setXIncludeAware(false);
        f.setExpandEntityReferences(false);
        f.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        f.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        f.setFeature("http://xml.org/sax/features/external-general-entities", false);
        f.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
        f.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        f.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        f.setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        require(f.isNamespaceAware() && !f.isValidating() && !f.isXIncludeAware()
                && !f.isExpandEntityReferences() && f.getFeature(XMLConstants.FEATURE_SECURE_PROCESSING)
                && f.getFeature("http://apache.org/xml/features/disallow-doctype-decl")
                && !f.getFeature("http://xml.org/sax/features/external-general-entities")
                && !f.getFeature("http://xml.org/sax/features/external-parameter-entities")
                && !f.getFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd")
                && "".equals(f.getAttribute(XMLConstants.ACCESS_EXTERNAL_DTD))
                && "".equals(f.getAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA)));
        var parser = f.newDocumentBuilder();
        parser.setEntityResolver((publicId, systemId) -> { throw new SAXException("HOLD_MANIFEST_VERIFY_XML"); });
        parser.setErrorHandler(new DefaultHandler() {
            @Override public void warning(SAXParseException ignored) throws SAXException { throw new SAXException("HOLD_MANIFEST_VERIFY_XML"); }
            @Override public void error(SAXParseException ignored) throws SAXException { throw new SAXException("HOLD_MANIFEST_VERIFY_XML"); }
            @Override public void fatalError(SAXParseException ignored) throws SAXException { throw new SAXException("HOLD_MANIFEST_VERIFY_XML"); }
        });
        var doc = parser.parse(new ByteArrayInputStream(bytes));
        require(doc.getDoctype() == null);
        Element top = doc.getDocumentElement();
        require(unqualified(top, "manifest")
                && "ru.danchenko.courtmonitor.commercial".equals(top.getAttributeNS(null, "package")));
        var applications = doc.getElementsByTagNameNS("*", "application");
        require(applications.getLength() == 1);
        Element application = (Element) applications.item(0);
        require(unqualified(application, "application") && application.getParentNode().isSameNode(top));
        var providers = doc.getElementsByTagNameNS("*", "provider");
        require(providers.getLength() == 1);
        Element provider = (Element) providers.item(0);
        require(unqualified(provider, "provider") && provider.getParentNode().isSameNode(application));
        attributes(provider, Map.of("name", "androidx.startup.InitializationProvider",
                "authorities", "ru.danchenko.courtmonitor.commercial.androidx-startup", "exported", "false"));
        Element initializer = soleChild(provider, true);
        require(unqualified(initializer, "meta-data"));
        attributes(initializer, Map.of("name", "androidx.profileinstaller.ProfileInstallerInitializer",
                "value", "androidx.startup"));
        soleChild(initializer, false);
    }

    @TaskAction
    public final void verifyManifest() {
        String category = "HOLD_MANIFEST_VERIFY_ACTION_GATE";
        try {
            require(scope != null && selected != null && initial != null && !consumed);
            consumed = true;
            category = "HOLD_MANIFEST_VERIFY_READ";
            byte[] bytes = readBounded(scope, selected, initial);
            category = "HOLD_MANIFEST_VERIFY_XML_OR_SHAPE";
            verifyShape(bytes);
            category = "HOLD_MANIFEST_VERIFY_RECEIPT";
            String sha = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
            Path receipt = scope.resolve("manifest-verification.json");
            require(!Files.exists(receipt, LinkOption.NOFOLLOW_LINKS) && !Files.isSymbolicLink(receipt));
            String json = "{\"manifestBytes\":" + bytes.length + ",\"manifestSha256\":\"" + sha
                    + "\",\"soleProviderExpected\":true,\"authorityExpected\":true,\"exportedFalse\":true,"
                    + "\"soleExpectedInitializer\":true,\"noUnexpectedProviderAttributesOrChildren\":true,"
                    + "\"selectedOriginalAarBytesProven\":false,\"providerAccepted\":false}\n";
            Files.writeString(receipt, json, StandardCharsets.US_ASCII,
                    StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS);
        } catch (Exception ignored) {
            throw new GradleException(category);
        }
    }
}
