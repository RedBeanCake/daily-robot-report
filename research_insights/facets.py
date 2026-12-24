"""Evidence facets, not per-paper labels. Patterns operate on English abstract sentences."""
from collections import Counter
import re

TOPICS = {
    'world': ('具身世界模型', '给定一个动作，预测的未来能否用来决策？',
              '先看预测对象，再看谁使用预测。视频可以充当模拟器，特征可以给规划器计分，两者都要检验动作改变时模型是否跟着改变。'),
    'wam': ('世界动作模型', '控制器生成动作时，未来信息从哪里来？',
            '沿着训练与执行两条路径阅读。区分联合采样、未来特征监督和只在训练时使用的教师，再看动作编码、延迟与记忆如何限制闭环。'),
    'memory': ('具身记忆', '当关键线索离开视野，策略怎样判断下一步？',
               '把写入、更新和读取分开看。保留物体位置和记住任务做到哪一步，需要不同的干预实验。'),
    'vla': ('视觉语言动作模型', '怎样在有限的决策时间内保留操作所需的信息？',
            '聚焦推理开销。视觉端减少输入、动作端压缩生成步数和改变观测频率，会分别改变可见信息、生成误差与反馈延迟。'),
}

# Route names are stable within a schema revision. No dates, IDs or popularity signals.
ROUTES = {
    '模拟与反事实检验': ('world', '让生成器接受动作或策略输入，考察不同动作下的场景演化。', '画面逼真无法保证失败事件被保留，需在相同起点回放。'),
    '潜空间动力学': ('world', '预测状态特征的变化，为可达性或目标距离提供信号。', '离线轨迹可能只覆盖专家动作。可用同起点的动作扰动检查。'),
    '闭环规划与搜索': ('world', '以模型推演的代价选择动作，在真实反馈后重规划。', '重复搜索也会放大代价偏差，需同时报告规划预算与执行进度。'),
    '策略评测与失效诊断': ('world', '把模型当作待校验的评测器，检查预测与真实执行的一致性。', '策略排序、逐次试验判定与失败检出是三种不同的评测目标。'),
    '视频与动作联合生成': ('wam', '把观测和动作放入共同的生成过程，学习二者的耦合。', '需检查执行时是否生成视频、是否回填新观测及两种输出是否一致。'),
    '动作的视觉编码': ('wam', '把控制量写成能由视觉生成器处理的空间表示，再解码为动作。', '应将编码与解码误差从预测误差中拆开。'),
    '未来特征与动作预测': ('wam', '预测或对齐未来的特征，用它们约束动作分支或为动作提供条件。', '区分训练监督与部署输入，并检查未来信息是否只在训练时可见。'),
    '训练期教师与蒸馏': ('wam', '将预测模型的知识迁移给独立策略，分开核算训练和部署代价。', '需核对部署时是否仍运行教师或视频骨干。'),
    '动作去噪提速': ('wam', '在动作分支改变采样初态、步数或预测目标，缩短控制等待。', '核查是否微调、并行候选数和每次实际执行的动作步数。'),
    '策略的历史状态': ('wam', '将历史观测或任务进度带入后续的世界与动作预测。', '需与等长上下文对照，避免把更多输入带来的收益归给记忆结构。'),
    '导航轨迹与空间线索': ('memory', '保存路径、视点或环境状态，在之后的导航决策中再次利用。', '路径可回放并不保证环境变化后仍可通行。'),
    '操作中的状态保持': ('memory', '压缩历史观测，跨控制步维护物体或任务状态。', '遮挡、重复动作和任务切换要分开验证，注意过期状态。'),
    '视觉令牌筛选': ('vla', '在视觉编码或融合阶段减少送入后续层的视觉令牌。', '核对筛选自身成本，以及接触瞬间小物体线索是否丢失。'),
    '动作采样加速': ('vla', '减少动作生成所需的迭代或复用前一步计算。', '单步耗时不含完整传感器到动作链路，硬件与块长度需对齐。'),
    '动态环境下的时延评测': ('vla', '让环境在推理期间继续演化，检查真实延迟带来的执行偏差。', '区分阻塞仿真与连续时间评测，同时核对执行频率。'),
    '执行节奏与反馈': ('vla', '调整预测和执行的交叠，或动态选择何时重新观测。', '需在相同延迟下对比扰动后恢复，避免只看吞吐量。'),
}

# Second condition for each role comes from a research setting, not a generic backbone.
SETTINGS = {
    '机器人操作': r'manipulat|grasp|robot polic|robot action|robotic polic|robot control|robot learning|libero|robotwin',
    '具身导航': r'navigat|wayfinding|object goal',
    '人形运动': r'humanoid|biped|whole body',
    '足式移动': r'locomotion|quadruped|legged robot',
    '手术操作': r'surgical|surgery',
    '自动驾驶': r'driving vision language|autonomous driv|driving polic|traffic scenario',
    '灵巧手': r'dexterous|in hand|multi finger',
    '人类姿态': r'human pose|human motion|body pose|body motion|full body|human bod|hand pose',
    '第一视角': r'egocentric|first person',
    '具身策略': r'vision language action|\bvlas?\b|world action|\bwams?\b|embodied (?:polic|control)',
    '语言智能体': r'language agents?|llm agents?|agentic llm|tool use|tool calling',
}
ASPECTS = {
    '视觉令牌压缩': r'visual token pruner|prun.{0,45}tokens? to drop|(?:tokens?|visual).{0,32}(?:prun|sparsif|compression|reduction)|prun.{0,28}(?:visual|token)',
    '记忆写入': r'memory updates?|update.{0,24}memor|write.{0,25}memor|memor.{0,15}writ|memory with a fixed|memory module',
    '目标条件规划': r'goal conditioned|goal reaching|visual planning|planning horizon|model predictive control|action sequences?.{0,25}plann',
    '执行反馈': r'execution feedback|replann|re planning|closed loop planning|planning budget|stalled|early stopping',
    '记忆与消歧': r'native memor|streaming memor|memory recurrent|visual memor|episodic memor|memory bank|historical (?:context|observ|frame)|(?:history|memor).{0,32}(?:polic|manipulat|action)|partial observab|task state|long term memor|working memor|memory augment',
    '动作条件预测': r'\b(?:action condition|action controll|conditioned on (?:candidate )?action|action fidel|action respons|given (?:an? )?action)',
    '策略评测': r'policy evaluat|evaluat.{0,25}(?:robot )?policies|evaluat(?:e|ing|es) (?:the |robotic |video )?world models?|failure fidel|policy rank|world model evaluat',
    '潜空间预测': r'future dynamics directly in|latent world|jepa|latent (?:state|dynamics|prediction|representation)|predict.{0,20}(?:semantic|future feature|\blatent)',
    '联合建模': r'joint (?:distribution|generat|predict|model).{0,80}(?:action|video)|jointly (?:predict|generate|denoise|model).{0,65}(?:video|observations|frames|visual).{0,45}actions?|joint video (?:and )?action|video and action (?:jointly|together)|video action (?:generation|prediction)',
    '视动空间编码': r'action panel|visual action (?:map|representation)|canonical (?:coordinate|body) map|body.{0,30}(?:map|image).{0,40}representation|actions? as pixels|pixel aligned.{0,45}action',
    '姿态恢复': r'pose (?:recovery|reconstruction|estimat)|(?:reconstruct|recover|estimat|predict).{0,35}(?:body pose|body motion|full body|human pose)|motion capture from|body tracking|recover.{0,35}camera and body',
    '触觉融合': r'tactile|visuotactile|visuo tactile',
    '策略蒸馏': r'distill.{0,46}(?:polic|action|world|video)|(?:polic|action|world|video).{0,45}(?:distill|teacher)|training time teacher',
    '自适应执行长度': r'execution horizons?|execution prefix|how many actions|when to observe',
    '动作起点分布': r'action structured prior|flow initialization|initial noise|noise initialization|source distribution|gaussian source|action initialization',
    '模拟失败保真': r'false success|failure fidel|simulate robot action failures|imagined (?:success|failure)',
    '异步控制': r'asynchronous|execution horizon|action chunking|action horizon|inference delay',
    '少步生成': r'one step|single step|few step|one pass|single forward pass|without denoising',
    '仿真迁移': r'sim to real|sim2real|simulation to real|real to sim',
    '跨本体迁移': r'cross embodiment|embodiment transfer|across embodiments',
    '人类示范迁移': r'human demonstration|human videos?|egocentric (?:human )?videos?',
    '失败监测': r'failure (?:detection|prediction|monitoring|recovery)|detect.{0,18}failur',
    '逆动力学': r'inverse dynamics|infer.{0,18}actions? from',
    '强化学习后训练': r'rl post training|reinforcement learning post training|reinforcement fine tuning|rl fine tuning',
    '长时任务': r'long horizon|long term task|multi stage task',
    '几何条件': r'geometric (?:prior|condition|supervision)|3d (?:geometric|geometry|grounding|representation)',
    '接触力信号': r'force (?:control|feedback|sensing)|contact force|force torque|compliance control',
}
BENCH = ('LIBERO-Plus', 'LIBERO', 'RoboTwin', 'RMBench', 'RoboMME', 'OGBench', 'RxR-CE', 'LIBERO-Belt', 'CALVIN', 'Ego-Exo4D', 'Ego4D',
         'Meta-World', 'DROID', 'BridgeData', 'Open X-Embodiment', 'RLBench', 'ManiSkill',
         'SimplerEnv', 'RoboCasa', 'PushT', 'Habitat', 'R2R', 'nuScenes', 'Waymo', 'BEHAVIOR-1K')


def normalize(s):
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def classify(title, abstract):
    """Return route hypotheses with abstract support, even for an untitled variant."""
    if not abstract:
        return [], [], [], {}, '', {}
    sentences = re.split(r'(?<=[.?!])\s+(?=[A-Z])', abstract)
    lines = [normalize(line) for line in sentences]
    a, t = normalize(abstract), normalize(title)
    settings = [k for k, pat in SETTINGS.items() if re.search(pat, a)]
    aspects = [k for k, pat in ASPECTS.items() if re.search(pat, a)]
    ben = [b for b in BENCH if re.search(r'\b' + normalize(b) +
           (r'(?! plus| belt)' if b == 'LIBERO' else r'(?: 2|2)?' if b == 'RoboTwin' else '') + r'\b', a)]
    # Skill/text compression and generic token counts are not visual evidence.
    if '视觉令牌压缩' in aspects and not re.search(
            r'visual tokens?|image tokens?|visual tokenization|patch token|tokens? (?:in|of) (?:a |the )?image', a):
        aspects.remove('视觉令牌压缩')
    support = {}

    def strength(line):
        return (2 * bool(re.search(r'\b(?:we|our|introduces?|proposes?|presents?)\b', line))
                - 3 * bool(re.search(r'\b(?:existing|previous|many recent|prior work|baselines?)\b', line)))

    def evidence(pattern, exclude=None):
        matches = [i for i, line in enumerate(lines) if re.search(pattern, line)
                   and not (exclude and re.search(exclude, line))]
        if matches:
            return sentences[max(matches, key=lambda i: strength(lines[i]))]
        return ''

    def add(name, condition, pattern):
        if condition and (quote := evidence(pattern)):
            support[name] = quote

    def has(*keys):
        return any(k in aspects or k in settings for k in keys)

    # A stated omission, comparative baseline or a generic first sentence about a
    # model family is not sufficient support for the proposed method.
    teacher = evidence(r'training time teacher|frozen teacher|world to action distillation|'
                       r'(?:action|video action self|policy) distillation|distill.{0,55}into (?:an? )?(?:action|polic)',
                       r'\b(?:no|without|avoid|eliminates?|unlike|rather than|prior|existing)\b.{0,95}(?:distill|teacher)|teacher forcing')
    if not teacher and '策略蒸馏' in aspects:
        aspects.remove('策略蒸馏')
    memory = evidence(r'state evolution|memory updates?|memor(?:y|ies)|history aware|historical observations|episodic|persistent (?:task|world)',
                      r'memory free|memory (?:cost|usage|footprint|overhead|bandwidth)|without (?:any )?memory|gpu memory')
    if not memory and '记忆与消歧' in aspects:
        aspects.remove('记忆与消歧')
    joint = evidence(r'joint (?:distribution|prediction|generation).{0,48}(?:observations|frames|video).{0,42}actions?|'
                     r'jointly (?:predicts|generates|denoises|predicting|generating).{0,60}(?:videos?|frames|observations).{0,45}actions?|'
                     r'(?:condition|generate|unify|model).{0,28}video action generation',
                     r'^(?:existing|recent|most|current|prior|previous|world action models)|decodes? robot actions? solely|without.{0,20}(?:video|joint)')
    if not joint and '联合建模' in aspects:
        aspects.remove('联合建模')

    world = re.search(r'world model|world state action|\bjepa\b', a)
    robot = has('机器人操作', '具身导航', '人形运动', '足式移动', '灵巧手', '具身策略')
    planning = re.search(r'planning|planner|model predictive control|goal reaching', a)
    wam = re.search(r'world action|\bwams?\b|world state action|world to action', a)
    vla = re.search(r'\bvlas?\b|vision language action', a)
    # Planning over sentences can cite a visual JEPA without acting in a physical world.
    symbolic = re.search(r'language reasoning|planning over language|theorem proving|mathematical reasoning', t)
    if world and not symbolic and (robot or (planning and not has('语言智能体', '自动驾驶'))):
        assessing = ((has('策略评测') and re.search(r'evaluat|fidel|benchmark|agreement|faithful|misjudge', t))
                     or ('benchmark' in t and re.search(r'(?:evaluat|toolkit).{0,90}\bacwms?\b', a))
                     or (re.search('misjudg|diagnos|misrank', t) and 'candidate executions' in a))
        add('策略评测与失效诊断', assessing, r'failure|verdict|evaluat|agreement|faithful|candidate executions')
        if not assessing:
            # Require the action signal and the simulator/forecast to belong together.
            # A training-only auxiliary loss plus a simulator used for evaluation is insufficient.
            simulation = evidence(r'\baction (?:conditioned|controllable).{0,75}(?:world model|world simulat|'
                                  r'video|forecast|generat.{0,22}frame|simulation assets)|'
                                  r'(?:simulator|video world model).{0,50}conditioned on (?:candidate )?action',
                                  r'training only|separate benchmarks|\breview\b|existing|previous|prior work')
            if simulation and not planning:
                support['模拟与反事实检验'] = simulation
            add('潜空间动力学', has('潜空间预测') and planning and not wam, ASPECTS['潜空间预测'])
            add('闭环规划与搜索', planning and re.search(r'planner|planning|search|plan |mpc|replan|goal reaching', t),
                r'planner|search|replann|model predictive control|mpc|cost function|trajectory optim|planning')
    if robot and (wam or (world and (joint or has('视动空间编码') or teacher))):
        if joint:
            support['视频与动作联合生成'] = joint
        add('动作的视觉编码', has('视动空间编码'), ASPECTS['视动空间编码'])
        add('未来特征与动作预测', has('潜空间预测') and re.search(r'future|foresight|predictive representation', a)
            and re.search('action|polic', a) and not has('策略评测'),
            r'future (?:scene |semantic |visual )?(?:latents?|features?)|future dynamics directly in|'
            r'latent world model|jepa|latent (?:frame|state|dynamics|prediction|representation)|predict latent action targets')
        if teacher:
            support['训练期教师与蒸馏'] = teacher
        add('动作去噪提速', wam and has('少步生成') and re.search('denois|one step|single step|few step|flow initialization', t)
            and re.search('action|inference|latency', a), ASPECTS['少步生成'])
        if memory and 'benchmark' not in t and has('记忆与消歧') and re.search('memor|history|persistent|recall|cache|tempor', t):
            support['策略的历史状态'] = memory
    if robot and memory and 'benchmark' not in t and has('记忆与消歧') and re.search('memor|history|persistent|recall|cache|episodic|past', t):
        if has('具身导航'):
            support['导航轨迹与空间线索'] = memory
        elif has('机器人操作', '灵巧手'):
            support['操作中的状态保持'] = memory
    if vla and robot:
        add('视觉令牌筛选', has('视觉令牌压缩') and re.search('prun|token|spars|compress', t) and not has('自动驾驶'), ASPECTS['视觉令牌压缩'])
        add('动作采样加速', has('少步生成') and re.search('without denoising|one pass|one step|few step|fast sampling|single step', t),
            ASPECTS['少步生成'])
        add('动态环境下的时延评测', 'benchmark' in t and re.search('in motion|moving|dynamic', a),
            r'latency|asynchronous|inference time')
        add('执行节奏与反馈', re.search('execution horizon|asynchronous|real time|feedback', t),
            r'execution horizon|asynchronous inference|asynchronous execution|asynchronous control|asynchronous action')
    if not re.search('world model|simulat|imagined', a) and '模拟失败保真' in aspects:
        aspects.remove('模拟失败保真')
    if '动作起点分布' in aspects and (not has('机器人操作', '具身策略', '自动驾驶')
                                     or not re.search('flow|generative polic|diffusion', a)):
        aspects.remove('动作起点分布')
    # Distinguish an input used by a method from a sensor or estimator it avoids.
    skip = {
        '姿态恢复': r'pose estimation.{0,50}(?:vulnerable|unreliable)|^(?:existing|previous) methods',
        '接触力信号': r'without (?:any )?force|^existing (?:refinement )?methods|usual remedy',
        '触觉融合': r'without .{0,35}tactile (?:sensing|sensors|hardware)|no tactile input',
    }
    cues = {k: line for k in aspects if (line := evidence(ASPECTS[k], skip.get(k)))}
    aspects = list(cues)
    quote = sentences[max(range(len(lines)), key=lambda i: strength(lines[i]) +
                          min(3, sum(bool(re.search(ASPECTS[k], lines[i])) for k in aspects)))]
    return settings, aspects, ben, support, quote, cues


STOP = set("""the for that are was and from this these those how with can have has into than but their when using
our more across not such under through both only which other also one given used use achieve new out its without
where while over most two between existing they each recent show first propose present introduce paper work based
approach framework method model system results data performance achieves baseline training train trained learning
task benchmark real world robot robotic action vision language agent agents policy policies control manipulation
experiment extensive challenge problem evaluation representation generation image video large scale transformer
network deep foundation general different state art well current multiple enables better demonstrate high
significant significantly improve improves improvement compared prior previous open source code available project
https github com research novel dataset however often setting design provide address test""".split())


def keywords(s):
    words = [w[:-1] if w.endswith('s') and not w.endswith(('ss', 'us', 'is')) and len(w) > 4 else w
             for w in normalize(s).split() if len(w) > 2 and not w.isdigit()]
    return [w for w in words if w not in STOP]


def features(p):
    settings, aspects, benchmarks, support, quote, cues = classify(p.title, p.abstract)
    terms = Counter(keywords(p.title) * 3 + keywords(p.abstract))

    return dict(cues=cues, settings=settings, aspects=aspects, benchmarks=benchmarks, routes=list(support), support=support,
                terms=dict(terms.most_common(90)), quote=quote)
