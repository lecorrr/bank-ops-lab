package lab.bankops.bo.domain;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.Supplier;
import java.util.regex.Pattern;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.xml.sax.ErrorHandler;
import org.xml.sax.SAXException;
import org.xml.sax.SAXParseException;

/**
 * Reads an ISO 20022 pain.001.001.09 customer credit transfer initiation, the format corporate
 * clients export from their accounting systems, into a validated {@link PaymentBatch}.
 *
 * <p>Only what a hryvnia transfer inside Ukraine needs is read: the payer account, the payee's
 * account, name and tax id, the amount, the purpose and the priority. DTDs are refused outright,
 * which also blocks external entities (XXE) and entity expansion bombs.
 */
public final class Pain001Parser {

    public static final String NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09";
    public static final int MAX_ORDERS = 100;

    /** ISO 20022 Max35Text without control characters. */
    private static final Pattern MAX35_TEXT = Pattern.compile("[^\\p{Cntrl}]{1,35}");
    private static final Pattern COUNT = Pattern.compile("[1-9]\\d{0,14}");
    private static final int MAX_NAME_LENGTH = 140;
    private static final int MAX_PURPOSE_LENGTH = 140;

    public PaymentBatch parse(byte[] xml) {
        Element root = read(xml).getDocumentElement();
        if (!NAMESPACE.equals(root.getNamespaceURI()) || !"Document".equals(root.getLocalName())) {
            throw new ValidationException("Document", "expected a pain.001.001.09 document");
        }
        Element initiation = child(root, "CstmrCdtTrfInitn", "Document");
        Element header = child(initiation, "GrpHdr", "GrpHdr");
        String msgId = max35(text(child(header, "MsgId", "GrpHdr")), "GrpHdr/MsgId");
        int declaredCount = count(text(child(header, "NbOfTxs", "GrpHdr")));

        List<Element> paymentInfos = children(initiation, "PmtInf");
        if (paymentInfos.isEmpty()) {
            throw new ValidationException("PmtInf", "at least one payment information block is required");
        }
        List<PaymentOrder> orders = new ArrayList<>();
        for (int i = 0; i < paymentInfos.size(); i++) {
            orders.addAll(paymentInfo(paymentInfos.get(i), "PmtInf[" + (i + 1) + "]"));
            if (orders.size() > MAX_ORDERS) {
                throw new ValidationException("CdtTrfTxInf", "a document holds at most " + MAX_ORDERS + " transfers");
            }
        }
        if (orders.size() != declaredCount) {
            throw new ValidationException("GrpHdr/NbOfTxs",
                    "declares " + declaredCount + " transfers but the document holds " + orders.size());
        }
        PaymentBatch batch = new PaymentBatch(msgId, orders);
        Element controlSum = optionalChild(header, "CtrlSum");
        if (controlSum != null) {
            Amount declared = withLocation("GrpHdr/CtrlSum", () -> Amount.parse(text(controlSum)));
            if (declared.minorUnits() != batch.totalMinorUnits()) {
                throw new ValidationException("GrpHdr/CtrlSum", "does not match the sum of the transfers");
            }
        }
        requireUniqueEndToEndIds(orders);
        return batch;
    }

    private static List<PaymentOrder> paymentInfo(Element info, String path) {
        String method = text(child(info, "PmtMtd", path));
        if (!"TRF".equals(method)) {
            throw new ValidationException(path + "/PmtMtd", "only credit transfers (TRF) are accepted");
        }
        Iban payer = iban(descendant(info, path, "DbtrAcct", "Id", "IBAN"), path + "/DbtrAcct/Id/IBAN");
        Priority priority = priority(info, path, Priority.NORM);

        List<Element> transfers = children(info, "CdtTrfTxInf");
        if (transfers.isEmpty()) {
            throw new ValidationException(path + "/CdtTrfTxInf", "at least one transfer is required");
        }
        List<PaymentOrder> orders = new ArrayList<>(transfers.size());
        for (int j = 0; j < transfers.size(); j++) {
            orders.add(transfer(transfers.get(j), payer, priority, path + "/CdtTrfTxInf[" + (j + 1) + "]"));
        }
        return orders;
    }

    private static PaymentOrder transfer(Element transfer, Iban payer, Priority blockPriority, String path) {
        String endToEndId = max35(text(descendant(transfer, path, "PmtId", "EndToEndId")), path + "/PmtId/EndToEndId");

        Element instructed = descendant(transfer, path, "Amt", "InstdAmt");
        if (!"UAH".equals(instructed.getAttribute("Ccy"))) {
            throw new ValidationException(path + "/Amt/InstdAmt", "only hryvnia (Ccy=\"UAH\") is accepted");
        }
        Amount amount = withLocation(path + "/Amt/InstdAmt", () -> Amount.parse(text(instructed)));

        Element creditor = child(transfer, "Cdtr", path);
        String payeeName = withLocation(path + "/Cdtr/Nm",
                () -> Texts.required(text(child(creditor, "Nm", path + "/Cdtr")), "Nm", MAX_NAME_LENGTH));
        TaxId payeeTaxId = withLocation(path + "/Cdtr/Id", () -> new TaxId(text(creditorId(creditor, path + "/Cdtr"))));
        Iban payee = iban(descendant(transfer, path, "CdtrAcct", "Id", "IBAN"), path + "/CdtrAcct/Id/IBAN");
        String purpose = withLocation(path + "/RmtInf/Ustrd",
                () -> Texts.required(text(descendant(transfer, path, "RmtInf", "Ustrd")), "Ustrd", MAX_PURPOSE_LENGTH));

        return new PaymentOrder(endToEndId, payer, payee, payeeName, payeeTaxId, amount, purpose,
                priority(transfer, path, blockPriority));
    }

    /** A block sets the priority of its transfers, and a transfer may set its own. */
    private static Priority priority(Element parent, String path, Priority inherited) {
        Element paymentType = optionalChild(parent, "PmtTpInf");
        Element priority = paymentType == null ? null : optionalChild(paymentType, "InstrPrty");
        if (priority == null) {
            return inherited;
        }
        return switch (text(priority)) {
            case "HIGH" -> Priority.HIGH;
            case "NORM" -> Priority.NORM;
            default -> throw new ValidationException(path + "/PmtTpInf/InstrPrty", "must be HIGH or NORM");
        };
    }

    /** A company carries its code in OrgId, a sole proprietor in PrvtId. */
    private static Element creditorId(Element creditor, String path) {
        Element id = child(creditor, "Id", path);
        Element party = optionalChild(id, "OrgId");
        if (party == null) {
            party = optionalChild(id, "PrvtId");
        }
        if (party == null) {
            throw new ValidationException(path + "/Id", "needs OrgId or PrvtId with the payee's tax id");
        }
        return descendant(party, path + "/Id/" + party.getLocalName(), "Othr", "Id");
    }

    private static void requireUniqueEndToEndIds(List<PaymentOrder> orders) {
        Set<String> seen = new HashSet<>();
        for (PaymentOrder order : orders) {
            if (!seen.add(order.endToEndId())) {
                throw new ValidationException("PmtId/EndToEndId", "\"" + order.endToEndId() + "\" appears more than once");
            }
        }
    }

    private static Iban iban(Element element, String location) {
        return withLocation(location, () -> new Iban(text(element)));
    }

    private static String max35(String value, String location) {
        if (!MAX35_TEXT.matcher(value).matches()) {
            throw new ValidationException(location, "must be 1 to 35 printable characters");
        }
        return value;
    }

    private static int count(String value) {
        if (!COUNT.matcher(value).matches()) {
            throw new ValidationException("GrpHdr/NbOfTxs", "must be a positive whole number");
        }
        long count = Long.parseLong(value);
        if (count > MAX_ORDERS) {
            throw new ValidationException("GrpHdr/NbOfTxs", "a document holds at most " + MAX_ORDERS + " transfers");
        }
        return (int) count;
    }

    private static <T> T withLocation(String location, Supplier<T> parse) {
        try {
            return parse.get();
        } catch (ValidationException e) {
            throw e.at(location);
        }
    }

    private static Element descendant(Element start, String path, String... names) {
        Element current = start;
        String currentPath = path;
        for (String name : names) {
            current = child(current, name, currentPath);
            currentPath = currentPath + "/" + name;
        }
        return current;
    }

    private static Element child(Element parent, String name, String path) {
        Element child = optionalChild(parent, name);
        if (child == null) {
            throw new ValidationException(path + "/" + name, "is required");
        }
        return child;
    }

    /** Returns the first child element with this name in the pain.001 namespace, or null. */
    private static Element optionalChild(Element parent, String name) {
        for (Node node = parent.getFirstChild(); node != null; node = node.getNextSibling()) {
            if (isElement(node, name)) {
                return (Element) node;
            }
        }
        return null;
    }

    private static List<Element> children(Element parent, String name) {
        List<Element> children = new ArrayList<>();
        for (Node node = parent.getFirstChild(); node != null; node = node.getNextSibling()) {
            if (isElement(node, name)) {
                children.add((Element) node);
            }
        }
        return children;
    }

    private static boolean isElement(Node node, String name) {
        return node.getNodeType() == Node.ELEMENT_NODE
                && NAMESPACE.equals(node.getNamespaceURI())
                && name.equals(node.getLocalName());
    }

    private static String text(Element element) {
        return element.getTextContent().strip();
    }

    private static Document read(byte[] xml) {
        try {
            DocumentBuilder builder = secureFactory().newDocumentBuilder();
            builder.setErrorHandler(RethrowingErrorHandler.INSTANCE);
            return builder.parse(new ByteArrayInputStream(xml));
        } catch (SAXException e) {
            throw new ValidationException("Document", "is not well-formed XML without a DTD (" + e.getMessage() + ")");
        } catch (IOException e) {
            throw new UncheckedIOException("reading an in-memory document failed", e);
        } catch (ParserConfigurationException e) {
            throw new IllegalStateException("the XML parser rejected the secure settings", e);
        }
    }

    /** A new factory per document: DocumentBuilderFactory is not safe to share between threads. */
    private static DocumentBuilderFactory secureFactory() throws ParserConfigurationException {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        factory.setXIncludeAware(false);
        factory.setExpandEntityReferences(false);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
        factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        return factory;
    }

    /** Turns parser warnings and errors into exceptions instead of lines on stderr. */
    private enum RethrowingErrorHandler implements ErrorHandler {
        INSTANCE;

        @Override
        public void warning(SAXParseException exception) throws SAXException {
            throw exception;
        }

        @Override
        public void error(SAXParseException exception) throws SAXException {
            throw exception;
        }

        @Override
        public void fatalError(SAXParseException exception) throws SAXException {
            throw exception;
        }
    }
}
