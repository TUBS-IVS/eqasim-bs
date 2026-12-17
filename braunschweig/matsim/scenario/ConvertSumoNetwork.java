import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.matsim.api.core.v01.Id;
import org.matsim.api.core.v01.network.Link;
import org.matsim.api.core.v01.network.Network;
import org.matsim.api.core.v01.network.Node;
import org.matsim.contrib.sumo.SumoNetworkConverter;
import org.matsim.contrib.sumo.SumoNetworkConverter.LaneRestriction;
import org.matsim.contrib.sumo.SumoNetworkConverter.TurnRestriction;
import org.matsim.core.network.NetworkUtils;
import org.matsim.core.network.turnRestrictions.DisallowedNextLinksUtils;
import org.matsim.core.scenario.ProjectionUtils;

/** Export the native SUMO topology before MATSim selects routable components. */
public final class ConvertSumoNetwork {
  private static final String TYPE_ALIAS_MARKER = "|eqasim-source:";

  private record ImportedLink(Link link, Set<String> modes) {}

  public static void main(String[] args) throws Exception {
    var sumoPath = Path.of(args[0]);
    var conversionPath = Path.of(args[1]);
    var networkPath = Path.of(args[2]);
    String featuresPath = args[3];
    String geometryPath = args[4];
    String crs = args[5];
    var network = NetworkUtils.createNetwork();
    Map<String, ImportedLink> imported = new LinkedHashMap<>();
    var converter =
        SumoNetworkConverter.newInstance(
            List.of(conversionPath),
            networkPath,
            crs,
            crs,
            0.9,
            LaneRestriction.IGNORE,
            TurnRestriction.ADD_TURN_RESTRICTIONS);
    var sumo = converter.convert(recordImportedLinks(network, imported));

    // Keep SUMO edge IDs even when the converter's routability cleanup removes a link
    // or inserts a coloured link for a restriction. Use the converter's own attributes,
    // including the turn restrictions it computed. The SUMO XML retains lane permissions
    // and connections for the subsequent directed OSM correction.
    var nativeNetwork = NetworkUtils.createNetwork();
    int removedLinks = 0;
    int changedModes = 0;
    for (String id : sumo.getEdges().keySet()) {
      var source = imported.get(id);
      if (source == null) {
        throw new IllegalStateException("MATSim did not create SUMO edge " + id);
      }
      var link = source.link();
      if (!network.getLinks().containsKey(link.getId())) {
        removedLinks++;
      }
      if (!source.modes().equals(link.getAllowedModes())) {
        changedModes++;
      }
      var copy =
          NetworkUtils.createAndAddLink(
              nativeNetwork,
              link.getId(),
              copyNode(nativeNetwork, link.getFromNode()),
              copyNode(nativeNetwork, link.getToNode()),
              link.getLength(),
              link.getFreespeed(),
              link.getCapacity(),
              link.getNumberOfLanes());
      copy.setAllowedModes(source.modes());
      link.getAttributes().getAsMap().forEach(copy.getAttributes()::putAttribute);
      if (copy.getAttributes().getAttribute("type") instanceof String type) {
        int marker = type.indexOf(TYPE_ALIAS_MARKER);
        if (marker >= 0) {
          copy.getAttributes().putAttribute("type", type.substring(marker + TYPE_ALIAS_MARKER.length()));
        }
      }
    }

    // Drop individual restrictions that reference a missing or mode-incompatible link
    // after restoring native topology, including any removed cleaner-generated links.
    DisallowedNextLinksUtils.clean(nativeNetwork);
    ProjectionUtils.putCRS(nativeNetwork, crs);
    NetworkUtils.writeNetwork(nativeNetwork, networkPath.toString());
    // Feature classification also looks at neighbouring edges. Read the original
    // SUMO network when capacity aliases were needed so all such features stay native.
    var rawSumo = sumoPath.equals(conversionPath)
        ? sumo
        : SumoNetworkConverter.readNetwork(sumoPath.toFile());
    converter.writeFeatures(rawSumo, featuresPath);
    converter.writeGeometry(rawSumo, geometryPath);
    System.out.printf("SUMO_IMPORT_CLEANER %d %d%n", removedLinks, changedModes);
  }

  private static Network recordImportedLinks(Network network, Map<String, ImportedLink> imported) {
    return (Network)
        Proxy.newProxyInstance(
            Network.class.getClassLoader(),
            new Class<?>[] {Network.class},
            (proxy, method, args) -> {
              if (method.getName().equals("addLink")) {
                var link = (Link) args[0];
                imported.putIfAbsent(
                    link.getId().toString(), new ImportedLink(link, Set.copyOf(link.getAllowedModes())));
              }
              try {
                return method.invoke(network, args);
              } catch (InvocationTargetException e) {
                throw e.getCause();
              }
            });
  }

  private static Node copyNode(Network network, Node original) {
    Id<Node> id = original.getId();
    var node = network.getNodes().get(id);
    if (node == null) {
      node = network.getFactory().createNode(id, original.getCoord());
      original.getAttributes().getAsMap().forEach(node.getAttributes()::putAttribute);
      network.addNode(node);
    }
    return node;
  }
}
