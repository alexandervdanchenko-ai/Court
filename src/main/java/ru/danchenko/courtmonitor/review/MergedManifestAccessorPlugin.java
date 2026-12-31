package ru.danchenko.courtmonitor.review;

import com.android.build.api.artifact.SingleArtifact;
import com.android.build.api.variant.ApplicationAndroidComponentsExtension;
import com.android.build.api.variant.ApplicationVariant;
import org.gradle.api.Action;
import org.gradle.api.GradleException;
import org.gradle.api.Plugin;
import org.gradle.api.Project;
import org.gradle.api.file.RegularFile;
import org.gradle.api.provider.Provider;

public final class MergedManifestAccessorPlugin implements Plugin<Project> {
    private static final String RECEIPT = "courtmonitorReviewMergedManifestProvider";

    @Override
    public void apply(Project project) {
        if (!":app".equals(project.getPath())
                || !project.getPluginManager().hasPlugin("com.android.application")) {
            throw new GradleException("HOLD_ACCESSOR_PROJECT");
        }
        ApplicationAndroidComponentsExtension components =
                project.getExtensions().getByType(ApplicationAndroidComponentsExtension.class);
        if (!"8.13.2".equals(components.getPluginVersion().getVersion())) {
            throw new GradleException("HOLD_ACCESSOR_AGP");
        }
        if (project.getExtensions().findByName(RECEIPT) != null) {
            throw new GradleException("HOLD_ACCESSOR_COLLISION");
        }
        components.onVariants(components.selector().withBuildType("release"),
                (Action<ApplicationVariant>) variant -> {
                    if (!"release".equals(variant.getName())
                            || project.getExtensions().findByName(RECEIPT) != null) {
                        throw new GradleException("HOLD_ACCESSOR_VARIANT");
                    }
                    Provider<RegularFile> manifest =
                            variant.getArtifacts().get(SingleArtifact.MERGED_MANIFEST.INSTANCE);
                    project.getExtensions().add(Provider.class, RECEIPT, manifest);
                });
    }
}
