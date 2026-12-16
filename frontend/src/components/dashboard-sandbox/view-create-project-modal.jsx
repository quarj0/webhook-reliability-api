import { SettingsDialog } from "../settings-dialog";

export function SandboxShowCreateProjectModal({
  setShowCreateProjectModal, newProjectName, setNewProjectName, newProjectEnv,
  setNewProjectEnv, handleCreateProject,
}) {
  const close = () => {
    setNewProjectName("");
    setNewProjectEnv("Production");
    setShowCreateProjectModal(false);
  };
  return <SettingsDialog title="Create Application Project" onClose={close}>
    <form className="space-y-3" onSubmit={handleCreateProject}>
      <label className="workspace-field">Project Display Name
        <input required maxLength={120} value={newProjectName} onChange={event => setNewProjectName(event.target.value)} placeholder="e.g. Checkout Core EU" />
      </label>
      <label className="workspace-field">Environment Label
        <select value={newProjectEnv} onChange={event => setNewProjectEnv(event.target.value)}>
          <option>Production</option>
          <option>Staging</option>
          <option>Development</option>
        </select>
      </label>
      <div className="workspace-actions justify-end">
        <button type="button" className="workspace-button workspace-button-alt" onClick={close}>Cancel</button>
        <button disabled={!newProjectName.trim()} type="submit" className="workspace-button">Provision Project</button>
      </div>
    </form>
  </SettingsDialog>;
}
