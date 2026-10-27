import type { BuildFeat, BuildInfo, BuildResponse } from '../types';
import { RulesMarkdown } from './RulesMarkdown';
import { SourcesList } from './SourcesList';

interface BuildResultsProps {
  response: BuildResponse;
}

function featLabel(feat: BuildFeat | string): string {
  if (typeof feat === 'string') return feat;
  return feat.via ? `${feat.name} (${feat.via})` : feat.name;
}

function itemLabel(item: { name: string; when?: string } | string): string {
  if (typeof item === 'string') return item;
  return item.when ? `${item.name} (${item.when})` : item.name;
}

function BuildCard({ build, problems }: { build: BuildInfo; problems: string[] }) {
  const who = [build.race, build.class, build.archetype && `(${build.archetype})`].filter(Boolean).join(' ');
  return (
    <section className="bg-white border border-gray-200 rounded-xl shadow-sm p-4">
      <h3 className="font-semibold text-gray-900">{build.name || 'Build'}</h3>
      {who && <p className="text-sm text-gray-700">{who}</p>}
      {build.summary && <p className="text-sm text-gray-600 mt-1">{build.summary}</p>}
      <dl className="mt-2 text-sm text-gray-700 space-y-0.5">
        {build.alternate_racial_traits && build.alternate_racial_traits.length > 0 && (
          <div><dt className="inline text-gray-500">Racial traits: </dt><dd className="inline">{build.alternate_racial_traits.join(', ')}</dd></div>
        )}
        {build.traits && build.traits.length > 0 && (
          <div><dt className="inline text-gray-500">Traits: </dt><dd className="inline">{build.traits.join(', ')}</dd></div>
        )}
      </dl>
      {build.levels && build.levels.length > 0 && (
        <div className="overflow-x-auto mt-3">
          <table className="w-full text-sm border-collapse">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-200">
                <th className="py-1 pr-3 font-medium w-10">Lvl</th>
                <th className="py-1 pr-3 font-medium">Feats</th>
                <th className="py-1 font-medium">Class features and choices</th>
              </tr>
            </thead>
            <tbody>
              {build.levels.map((lvl) => (
                <tr key={lvl.level} className="border-b border-gray-100 align-top">
                  <td className="py-1 pr-3 text-gray-500 tabular-nums">{lvl.level}</td>
                  <td className="py-1 pr-3">{(lvl.feats ?? []).map(featLabel).join('; ') || '–'}</td>
                  <td className="py-1 text-gray-700">
                    {[...(lvl.choices ?? []), ...(lvl.class_features ?? [])].join('; ') || '–'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {build.items && build.items.length > 0 && (
        <p className="text-sm text-gray-700 mt-2">
          <span className="text-gray-500">Items: </span>
          {build.items.map(itemLabel).join(', ')}
        </p>
      )}
      {build.tradeoff && (
        <p className="text-sm text-gray-700 mt-1">
          <span className="text-gray-500">Trade-off: </span>
          {build.tradeoff}
        </p>
      )}
      {problems.length > 0 && (
        <div className="mt-2 text-xs bg-amber-50 border border-amber-200 text-amber-800 rounded-lg px-3 py-2">
          <p className="font-medium mb-0.5">Prerequisite check</p>
          <ul className="list-disc pl-4 space-y-0.5">
            {problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/**
 * Builder-mode results: the survey of options that serve the goal, each
 * cited to the rules text the builder read, then the proposed builds as
 * level tables. Each build's feats were checked mechanically on the server
 * (feat prerequisites taken earlier, BAB, level and skill-rank minimums);
 * anything the check flags is shown under the build.
 */
export function BuildResults({ response }: BuildResultsProps) {
  const { survey, builds, legality, builds_unparsed, citations, sources, elapsed_ms, tool_calls } = response;
  return (
    <div className="mb-6 space-y-3">
      <div className="bg-white border border-gray-200 rounded-2xl rounded-bl-md px-4 py-3 shadow-sm">
        <RulesMarkdown content={survey} sources={sources} className="build-survey text-sm text-gray-800" />
      </div>
      {builds.map((build, i) => (
        <BuildCard key={i} build={build} problems={legality[i]?.problems ?? []} />
      ))}
      {builds_unparsed && <p className="text-sm text-gray-500">The builder returned no builds for this request.</p>}
      <SourcesList sources={sources} citations={citations} />
      <p className="text-xs text-gray-400">
        {builds.length} build{builds.length !== 1 ? 's' : ''} from {sources.length} options and rules read in{' '}
        {tool_calls} searches and reads. Took {(elapsed_ms / 1000).toFixed(0)}s. The builds are suggestions; the
        survey cites the rules text.
      </p>
    </div>
  );
}
