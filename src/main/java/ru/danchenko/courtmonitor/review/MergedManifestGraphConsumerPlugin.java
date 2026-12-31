package ru.danchenko.courtmonitor.review;

import com.android.build.api.artifact.SingleArtifact;
import com.android.build.api.variant.ApplicationAndroidComponentsExtension;
import com.android.build.api.variant.ApplicationVariant;
import java.util.List;
import org.gradle.api.Action;
import org.gradle.api.GradleException;
import org.gradle.api.Plugin;
import org.gradle.api.Project;
import org.gradle.api.file.RegularFile;
import org.gradle.api.provider.Provider;

public final class MergedManifestGraphConsumerPlugin implements Plugin<Project> {
    private static final String TASK = "courtmonitorReviewManifestGraph";
    private static final String TARGET = ":app:" + TASK;

    @Override
    public void apply(Project project) {
        if (!":app".equals(project.getPath())
                || !project.getPluginManager().hasPlugin("com.android.application")) {
            throw new GradleException("HOLD_MANIFEST_GRAPH_PROJECT");
        }
        if (!project.getGradle().getStartParameter().isDryRun()
                || !project.getGradle().getStartParameter().getTaskNames().equals(List.of(TARGET))) {
            throw new GradleException("HOLD_MANIFEST_GRAPH_DRY_RUN_ONLY");
        }
        ApplicationAndroidComponentsExtension components =
                project.getExtensions().getByType(ApplicationAndroidComponentsExtension.class);
        if (!"8.13.2".equals(components.getPluginVersion().getVersion())) {
            throw new GradleException("HOLD_MANIFEST_GRAPH_AGP");
        }
        if (project.getTasks().getNames().contains(TASK)) {
            throw new GradleException("HOLD_MANIFEST_GRAPH_COLLISION");
        }
        components.onVariants(components.selector().withBuildType("release"),
                (Action<ApplicationVariant>) variant -> {
                    if (!"release".equals(variant.getName())
                            || project.getTasks().getNames().contains(TASK)) {
                        throw new GradleException("HOLD_MANIFEST_GRAPH_VARIANT");
                    }
                    Provider<RegularFile> manifest =
                            variant.getArtifacts().get(SingleArtifact.MERGED_MANIFEST.INSTANCE);
                    project.getTasks().register(TASK, MergedManifestGraphConsumerTask.class,
                            (Action<MergedManifestGraphConsumerTask>) consumer ->
                                    consumer.getMergedManifest().set(manifest));
                });
    }
}
