package ru.danchenko.courtmonitor.review;

import com.android.build.api.artifact.SingleArtifact;
import com.android.build.api.variant.ApplicationAndroidComponentsExtension;
import com.android.build.api.variant.ApplicationVariant;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;
import org.gradle.api.Action;
import org.gradle.api.GradleException;
import org.gradle.api.Plugin;
import org.gradle.api.Project;
import org.gradle.api.Task;
import org.gradle.api.execution.TaskExecutionGraph;
import org.gradle.api.file.RegularFile;
import org.gradle.api.provider.Provider;
import org.gradle.api.tasks.TaskState;
import org.gradle.util.GradleVersion;

public final class MergedManifestVerifierPlugin implements Plugin<Project> {
    private static final String TASK = "courtmonitorReviewManifestGraph";
    private static final String TARGET = ":app:" + TASK;
    private static final String PRODUCER = ":app:processReleaseMainManifest";
    private static final Set<String> PATHS = Set.of(TARGET, PRODUCER,
            ":app:extractDeepLinksRelease", ":app:generateReleaseResValues",
            ":app:preBuild", ":app:preReleaseBuild");
    private static final Set<String> PROJECTS = Set.of(":", ":app", ":core");
    private final Set<String> arrived = new HashSet<>();
    private final Set<String> completed = new HashSet<>();
    private boolean graphApproved;

    private static void require(boolean value, String category) {
        if (!value) throw new GradleException(category);
    }

    private static String hashRows(List<String> rows) throws Exception {
        require(new HashSet<>(rows).size() == rows.size(), "HOLD_MANIFEST_VERIFY_GRAPH");
        Collections.sort(rows);
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest((String.join("\n", rows) + "\n").getBytes(StandardCharsets.US_ASCII)));
    }

    @Override
    public void apply(Project project) {
        require(":app".equals(project.getPath())
                && project.getPluginManager().hasPlugin("com.android.application"),
                "HOLD_MANIFEST_VERIFY_PROJECT");
        var start = project.getGradle().getStartParameter();
        require(start.isOffline() && start.getTaskNames().equals(List.of(TARGET))
                && start.getExcludedTaskNames().isEmpty()
                && !start.isParallelProjectExecutionEnabled() && start.getMaxWorkerCount() == 1
                && "8.13".equals(GradleVersion.current().getVersion()),
                "HOLD_MANIFEST_VERIFY_MODE");
        final boolean dryRun = start.isDryRun();
        require(dryRun || start.isRerunTasks(), "HOLD_MANIFEST_VERIFY_MODE");
        final Path scope = MergedManifestVerifierTask.checkedScope(project);
        ApplicationAndroidComponentsExtension components =
                project.getExtensions().getByType(ApplicationAndroidComponentsExtension.class);
        require("8.13.2".equals(components.getPluginVersion().getVersion()), "HOLD_MANIFEST_VERIFY_AGP");
        require(!project.getTasks().getNames().contains(TASK), "HOLD_MANIFEST_VERIFY_COLLISION");
        components.onVariants(components.selector().withBuildType("release"),
                (Action<ApplicationVariant>) variant -> {
                    require("release".equals(variant.getName())
                            && !project.getTasks().getNames().contains(TASK), "HOLD_MANIFEST_VERIFY_VARIANT");
                    Provider<RegularFile> manifest =
                            variant.getArtifacts().get(SingleArtifact.MERGED_MANIFEST.INSTANCE);
                    // Preserve producer metadata; if Gradle evaluates the provider,
                    // validate only location metadata. No file byte read here.
                    project.getTasks().register(TASK, MergedManifestVerifierTask.class,
                            (Action<MergedManifestVerifierTask>) verifier -> {
                                verifier.getMergedManifest().set(manifest.map(location -> {
                                    MergedManifestVerifierTask.checkedLocation(scope, location);
                                    return location;
                                }));
                                verifier.getMergedManifest().disallowChanges();
                            });
                });

        TaskExecutionGraph graph = project.getGradle().getTaskGraph();
        graph.whenReady((Action<TaskExecutionGraph>) ready -> {
            try {
                require(!graphApproved && arrived.isEmpty() && completed.isEmpty(), "HOLD_MANIFEST_VERIFY_GRAPH");
                List<Task> tasks = ready.getAllTasks();
                Set<String> paths = new HashSet<>();
                List<String> edges = new ArrayList<>();
                Task target = null;
                for (Task task : tasks) {
                    require(paths.add(task.getPath()) && task.getEnabled()
                            && task.getFinalizedBy().getDependencies(task).isEmpty(), "HOLD_MANIFEST_VERIFY_GRAPH");
                    if (TARGET.equals(task.getPath())) target = task;
                    for (Task dependency : ready.getDependencies(task)) {
                        require(tasks.contains(dependency), "HOLD_MANIFEST_VERIFY_GRAPH");
                        edges.add(task.getPath() + "\t" + dependency.getPath());
                    }
                }
                require(tasks.size() == 6 && paths.equals(PATHS) && target instanceof MergedManifestVerifierTask
                        && edges.size() == 7
                        && "5adf78ab9da59c01a039e99c2e05cd1ce63b81a890227e031f791f894faedcaf".equals(hashRows(edges)),
                        "HOLD_MANIFEST_VERIFY_GRAPH");
                Set<Task> roots = ready.getDependencies(target);
                require(roots.size() == 1 && PRODUCER.equals(roots.iterator().next().getPath()), "HOLD_MANIFEST_VERIFY_GRAPH");
                List<String> names = new ArrayList<>();
                Set<String> projects = new HashSet<>();
                for (Project member : project.getRootProject().getAllprojects()) {
                    require(projects.add(member.getPath()), "HOLD_MANIFEST_VERIFY_REGISTRY");
                    Set<String> taskNames = member.getTasks().getNames();
                    require(taskNames.size() > 0 && taskNames.size() <= 1000, "HOLD_MANIFEST_VERIFY_REGISTRY");
                    for (String name : taskNames) {
                        require(name.matches("[A-Za-z_][A-Za-z0-9_.-]{0,127}"), "HOLD_MANIFEST_VERIFY_REGISTRY");
                        names.add(member.getPath() + "\t" + name);
                    }
                }
                require(projects.equals(PROJECTS) && names.size() == 471
                        && "3660e9875c1c3d573b91f67429139c0c4e9eae10ffe750a93434ef081b7ab373".equals(hashRows(names)),
                        "HOLD_MANIFEST_VERIFY_REGISTRY");
                graphApproved = true;
            } catch (Exception ignored) {
                throw new GradleException("HOLD_MANIFEST_VERIFY_GRAPH_OR_REGISTRY");
            }
        });
        graph.beforeTask((Action<Task>) task -> {
            require(!dryRun && graphApproved && PATHS.contains(task.getPath())
                    && arrived.add(task.getPath()), "HOLD_MANIFEST_VERIFY_TASK_ARRIVAL");
            if (TARGET.equals(task.getPath())) {
                Set<String> dependencies = new HashSet<>(PATHS);
                dependencies.remove(TARGET);
                require(completed.equals(dependencies) && task instanceof MergedManifestVerifierTask,
                        "HOLD_MANIFEST_VERIFY_PRODUCER_ORDER");
                ((MergedManifestVerifierTask) task).prepare(scope);
            }
        });
        graph.afterTask((Action<Task>) task -> {
            TaskState state = task.getState();
            require(!dryRun && graphApproved && arrived.contains(task.getPath())
                    && completed.add(task.getPath()) && state.getFailure() == null,
                    "HOLD_MANIFEST_VERIFY_TASK_COMPLETION");
            if (PRODUCER.equals(task.getPath()) || TARGET.equals(task.getPath())) {
                require(state.getDidWork() && !state.getSkipped(), "HOLD_MANIFEST_VERIFY_REQUIRED_ACTION");
            }
        });
        project.getGradle().buildFinished(result -> {
            if (result.getFailure() == null) {
                require(graphApproved && (dryRun ? arrived.isEmpty() && completed.isEmpty()
                        : arrived.equals(PATHS) && completed.equals(PATHS)), "HOLD_MANIFEST_VERIFY_FINAL_STATE");
                if (!dryRun) project.getLogger().lifecycle("MANIFEST_VERIFIER_SIX_TASK_ACTION_RECEIPT_VERIFIED");
            }
        });
    }
}
